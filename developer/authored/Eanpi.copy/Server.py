# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Server

The server: the loop that reads every mount's /dev/fuse descriptor and
dispatches, and the operations the control socket asks for: making and
ending mounts, transfers, cancelling, status and stopping.

Requests are read and answered in one thread, the reading thread. It decides
whether each request is held, so a hold begins and changes between two
requests, and no request is in progress across the change. A transfer works
in another thread; what it needs done to the tables or the hold is posted to
the reading thread and done there, between two requests, by on_reader.

Before the loop runs, on_reader calls directly, so a test can make a mount
with a ChannelRecord, hand request bytes to request__take, the server's
dispatch, and read the replies back, with no FUSE and no thread.

One transfer runs at a time. Transfers, mounts and unmounts take the same
lock, so they are put in order.

The work functions print and log nothing. A program that wants a log line
for each mount, unmount and transfer gives the Server an out function.
"""

import os ,sys ,errno ,threading ,selectors ,queue ,resource ,importlib

import Protocol as P
import Operation
import Hold
import Mount
import Kernel
import Version

sys.setrecursionlimit(max(sys.getrecursionlimit() ,20000))


def silent(*argument):
  "an output function that prints nothing"
  pass


class Server:

  def __init__(self ,out=silent ,fuse=None):
    """fuse, a test argument, makes and ends the kernel's side of each mount;
    Mount.FUSE, the system calls, when None."""
    self.out = out
    self.fuse = fuse if fuse is not None else Mount.FUSE
    self.list_mount = []
    self.hold = Hold.Hold()
    self.lock_transfer = threading.Lock()
    self.thread_reader = None
    self.lock_reader = threading.RLock()   # orders posting a command against the loop's end
    self.queue_command = queue.Queue()
    self.fd_wake_read ,self.fd_wake_write = os.pipe2(os.O_CLOEXEC | os.O_NONBLOCK)
    self.selector = None
    self.is__stopping = False
    self.transfer_running = None     # {"id": ... ,"cancel": threading.Event() ,"list_mount": [...]}
    self.list_recovery_pending = []  # (store of the journal's mount ,transfer id ,stores needed)
    self.hook_recovery = None        # a test argument: given to each recovery as its hook
    self.control = None
    os.umask(0)

  # ----------------------------------------
  # the reading thread

  def request__take(self ,mount ,data):
    """The server's dispatch: holds the request in data, or answers it on
    the mount's channel."""
    request = P.request__unpack(data)
    if request.opcode == P.INTERRUPT:
      self.interrupt(mount ,request)
      return
    if self.hold.take(mount ,request): return
    self.request__answer(mount ,request)

  def request__answer(self ,mount ,request):
    reply = Operation.dispatch(mount ,request)
    if reply is None: return
    try:
      mount.channel.write(reply)
    except OSError as e:
      if e.errno == errno.ENOENT:
        self.reply__lost(mount ,request ,reply)
      elif e.errno != errno.ENODEV:
        raise

  def reply__lost(self ,mount ,request ,reply):
    """A reply the kernel did not take, as for a request interrupted: a node
    or handle it gave is taken back."""
    header ,payload = P.reply__unpack(reply)
    if header["error"] != 0 or request.opcode not in Operation.OPCODE_GIVING_NODE: return
    entry ,attr = P.entry__unpack(payload)
    mount.node_table.forget(entry["nodeid"] ,1)
    if request.opcode == P.CREATE:
      open_out = P.unpack("open_out" ,payload ,P.size("entry_out") + P.size("attr"))
      mount.handle_table.end(open_out["fh"])

  def interrupt(self ,mount ,request):
    """An INTERRUPT for a held request answers it at once with EINTR, and
    removes it from the queue. One for a request already answered is passed over."""
    held = self.hold.interrupt(mount ,request.field["unique"])
    if held is None: return
    try:
      mount.channel.write(P.reply__pack(held.request.unique ,error=errno.EINTR))
    except OSError:
      pass

  def release(self ,list_held):
    """Answers released requests, in the order they arrived, against the store as it is now."""
    for held in list_held:
      if held.mount in self.list_mount or held.mount.fd_fuse is None:
        self.request__answer(held.mount ,held.request)

  def on_reader(self ,function ,*argument):
    """Calls function on the reading thread, between two requests, and gives
    its result; directly when the loop is not running or this is that thread."""
    box = {}
    event = threading.Event()
    with self.lock_reader:
      is__direct = self.thread_reader is None or threading.current_thread() is self.thread_reader
      if not is__direct:
        self.queue_command.put((function ,argument ,box ,event))
        os.write(self.fd_wake_write ,b"x")
    if is__direct: return function(*argument)
    event.wait()
    if "error" in box: raise box["error"]
    return box.get("result")

  def command__run(self):
    try:
      while os.read(self.fd_wake_read ,4096): pass
    except BlockingIOError:
      pass
    while True:
      try:
        function ,argument ,box ,event = self.queue_command.get_nowait()
      except queue.Empty:
        return
      try:
        box["result"] = function(*argument)
      except BaseException as e:
        box["error"] = e
      event.set()

  def mount__read(self ,mount):
    try:
      data = os.read(mount.fd_fuse ,Operation.SIZE_READ_BUFFER)
    except OSError as e:
      if e.errno in (errno.EAGAIN ,errno.EINTR ,errno.ENOENT): return
      if e.errno == errno.ENODEV:
        self.mount__gone(mount)
        return
      raise
    if data: self.request__take(mount ,data)

  def loop(self):
    """Reads and answers requests until stopped and every mount has ended."""
    self.thread_reader = threading.current_thread()
    self.selector = selectors.DefaultSelector()
    self.selector.register(self.fd_wake_read ,selectors.EVENT_READ ,None)
    for mount in self.list_mount: self.mount__register(mount)
    try:
      while not (self.is__stopping and not self.list_mount):
        for key ,_ in self.selector.select():
          if key.data is None: self.command__run()
          elif key.data in self.list_mount: self.mount__read(key.data)
    finally:
      with self.lock_reader:
        self.thread_reader = None
        self.command__run()
        selector = self.selector
        self.selector = None
      selector.close()

  def wake(self):
    try:
      os.write(self.fd_wake_write ,b"x")
    except OSError:
      pass

  # ----------------------------------------
  # the mount list, changed on the reading thread

  def mount__register(self ,mount):
    if self.selector is not None and mount.fd_fuse is not None:
      os.set_blocking(mount.fd_fuse ,False)
      self.selector.register(mount.fd_fuse ,selectors.EVENT_READ ,mount)

  def mount__add(self ,mount):
    self.list_mount.append(mount)
    self.mount__register(mount)

  def mount__gone(self ,mount):
    """A mount whose connection ended: it is dropped, and its descriptors closed."""
    if mount not in self.list_mount: return
    self.list_mount.remove(mount)
    if self.selector is not None and mount.fd_fuse is not None:
      try:
        self.selector.unregister(mount.fd_fuse)
      except (KeyError ,ValueError):
        pass
    self.hold.drop__mount(mount)
    mount.close()

  def mount__find(self ,target):
    target = os.path.abspath(os.fsencode(target))
    for mount in self.list_mount:
      if mount.target == target: return mount
    return None

  def mount__find_store(self ,store):
    store = os.path.abspath(os.fsencode(store))
    for mount in self.list_mount:
      if mount.store == store: return mount
    return None

  # ----------------------------------------
  # holds, for a transfer

  def hold__wide(self ,list_mount):
    self.on_reader(self.hold.wide ,list_mount)

  def hold__narrow(self ,dict_key):
    self.on_reader(lambda: self.release(self.hold.narrow(dict_key)))

  def hold__end(self):
    self.on_reader(lambda: self.release(self.hold.end()))

  # ----------------------------------------
  # control operations

  def mount__make(self ,store ,target ,owner ,uid_map ,gid_map ,storage ,channel=None ,continuity="new"):
    """Makes a mount and serves it. Each open transfer of the storage's record
    that involves the store is recovered before it is served; when one waits
    for a person, the mount is refused, with EBUSY, naming it, until the
    person's choice is carried out by recover."""
    import Transfer
    with self.lock_transfer:
      if self.is__stopping: raise OSError(errno.ESHUTDOWN ,"the server is stopping")
      if self.mount__find(target) is not None:
        raise OSError(errno.EBUSY ,f"{target} is already an Eanpi mount")
      if self.mount__find_store(store) is not None:
        raise OSError(errno.EBUSY ,f"store {store} is already mounted")
      mount = Mount.Mount(store ,target ,owner ,uid_map ,gid_map ,storage ,continuity)
      try:
        list_recovery ,list_waiting = Transfer.recovery__mount(self ,mount)
        if list_waiting:
          raise OSError(errno.EBUSY ,f"transfer {', '.join(list_waiting)} waits for a person's choice: complete, rollback or keep")
        if channel is None: Mount.fuse__attach(mount ,self.fuse)
        else: mount.channel = channel
      except BaseException:
        mount.close()
        raise
      self.on_reader(self.mount__add ,mount)
      list_recovery += Transfer.recovery__retry(self)
    self.out("mount" ,f"{os.fsdecode(mount.store)} at {os.fsdecode(mount.target)}")
    for line in list_recovery: self.out("recovery" ,line)
    return list_recovery

  def recover(self ,storage ,id ,choice):
    """Carries out a person's choice, complete, rollback or keep, for a
    transfer waiting in the record of storage. Its stores are reached
    directly, not served, as they are while it waits. Returns the outcome."""
    import Transfer
    import IdMap
    Record = importlib.import_module("Transfer·Record")
    Recovery = importlib.import_module("Transfer·Recovery")
    with self.lock_transfer:
      filep = os.fsdecode(os.path.join(os.path.abspath(os.fsencode(storage)) ,Mount.PATH_TRANSFER ,Mount.FILEN_RECORD))
      with Record.open(filep) as record:
        row = record.row(id)
      if row is None: raise OSError(errno.ENOENT ,f"no transfer {id} in the record of {storage}")
      if row["state"] not in Record.STATE_OPEN: raise OSError(errno.EALREADY ,f"transfer {id} is {row['state']} already")
      list_opened = []
      try:
        def mount__reach(store ,storage_of):
          found = self.mount__find_store(bytes(store))
          if found is not None: return found
          m = Mount.Mount(bytes(store) ,bytes(store) ,(0 ,0) ,IdMap.IdMap([(0 ,0 ,1)]) ,IdMap.IdMap([(0 ,0 ,1)]) ,bytes(storage_of))
          list_opened.append(m)
          return m
        mount_destination = mount__reach(row["store_destination"] ,row["storage_destination"])
        if bytes(row["store_source"]) == bytes(row["store_destination"]): mount_source = mount_destination
        else: mount_source = mount__reach(row["store_source"] ,row["storage_source"])
        root = os.path.abspath(os.fsencode(storage))
        anchor = mount_destination if mount_destination.storage == root else mount_source
        try:
          line ,outcome = Transfer.recovery__one(self ,anchor ,id ,choice ,list_mount_extra=list_opened)
        except Recovery.Refused as e:
          raise OSError(errno.EINVAL ,str(e))
      finally:
        for m in list_opened: m.close()
    self.out("recover" ,line)
    return outcome

  def storage__mounts(self ,storage):
    root = os.path.abspath(os.fsencode(storage))
    return [m for m in list(self.list_mount) if m.storage == root]

  def storage_leaving(self ,storage ,is__cancel=False):
    """A storage about to be unplugged: its mounts are ended. Refused while a
    transfer involves it, unless is__cancel, when that transfer is undone
    first."""
    list_mount = self.storage__mounts(storage)
    running = self.transfer_running
    if running is not None and any(m in running["list_mount"] for m in list_mount):
      if not is__cancel: raise OSError(errno.EBUSY ,f"transfer {running['id']} involves the storage {storage}")
      running["cancel"].set()
    for m in list_mount:
      self.mount__end__wait(m.target)
    return [os.fsdecode(m.target) for m in list_mount]

  def storage_gone(self ,storage):
    """A storage pulled out: a transfer involving it is cancelled, and undone
    on the sides still present as far as it can be, the rest left for
    recovery; its mounts are ended lazily."""
    list_mount = self.storage__mounts(storage)
    running = self.transfer_running
    if running is not None and any(m in running["list_mount"] for m in list_mount):
      running["cancel"].set()
    for m in list_mount:
      self.mount__end__wait(m.target ,Kernel.MNT_DETACH)
    return [os.fsdecode(m.target) for m in list_mount]

  def mount__end__wait(self ,target ,flags=0):
    """Ends a mount, waiting for a transfer that involves it to end first."""
    import time
    while True:
      try:
        return self.mount__end(target ,flags)
      except OSError as e:
        if e.errno != errno.EBUSY or self.transfer_running is None: raise
      time.sleep(0.05)

  def mount__end(self ,target ,flags=0):
    """Unmounts a mount. Refused while a transfer involves it."""
    running = self.transfer_running
    mount = self.mount__find(target)
    if running is not None and mount is not None and mount in running["list_mount"]:
      raise OSError(errno.EBUSY ,f"transfer {running['id']} involves {target}")
    with self.lock_transfer:
      mount = self.mount__find(target)
      if mount is None: raise OSError(errno.ENOENT ,f"no Eanpi mount at {target}")
      Mount.end(mount ,flags)
      self.on_reader(self.mount__gone ,mount)
    self.out("unmount" ,os.fsdecode(mount.target))

  def transfer(self ,request ,hook=None ,observe=None):
    """Makes a transfer and returns its Result. hook, for tests, is called
    at each point of the transfer, and after each record; observe,
    for tests, is what the plan reads the system through."""
    import Transfer
    result = Transfer.run(self ,request ,hook ,observe)
    self.out("transfer" ,f"{request.id} {request.operation} {result.outcome}" + (f": {result.message}" if result.outcome == "error" else ""))
    for line in result.trace.splitlines(): self.out("trace" ,line)
    return result

  def cancel(self ,id):
    running = self.transfer_running
    if running is None or running["id"] != id:
      raise OSError(errno.ESRCH ,f"no transfer {id} is running")
    running["cancel"].set()

  def status(self):
    def make():
      running = None
      if self.transfer_running is not None:
        running = {"id": self.transfer_running["id"] ,"held": self.hold.count__held()}
      return {
        "mount": [m.description() for m in self.list_mount]
        ,"transfer": running
        ,"recovery": [{"store": os.fsdecode(s) ,"id": i ,"waiting_for": [os.fsdecode(n) for n in need]} for s ,i ,need in self.list_recovery_pending]
        ,"waiting_person": self.waiting__list()
      }
    return self.on_reader(make)

  def waiting__list(self):
    """Each transfer waiting for a person, in the records of the storages
    mounted: its storage, id, state and reason."""
    Record = importlib.import_module("Transfer·Record")
    result = []
    for storage in dict.fromkeys(m.storage for m in self.list_mount):
      filep = os.fsdecode(os.path.join(storage ,Mount.PATH_TRANSFER ,Mount.FILEN_RECORD))
      try:
        with Record.open(filep) as record:
          for id ,state ,reason in record.list__waiting():
            result.append({"storage": os.fsdecode(storage) ,"id": id ,"state": state ,"reason": reason})
      except Exception:
        pass
    return result

  def version(self):
    return Version.VERSION

  def stop(self ,is__wait=False):
    """Ends every mount and stops the loop. Refused while a transfer runs,
    unless is__wait, when it stops after the transfer is done or undone."""
    if not is__wait and self.transfer_running is not None:
      raise OSError(errno.EBUSY ,"a transfer is running")
    with self.lock_transfer:
      self.is__stopping = True
      for mount in list(self.list_mount):
        try:
          Mount.end(mount)
        except OSError:
          try:
            Mount.end(mount ,Mount.Kernel.MNT_DETACH)
          except OSError:
            pass
        self.on_reader(self.mount__gone ,mount)
        self.out("unmount" ,os.fsdecode(mount.target))
    self.wake()

  # ----------------------------------------
  # running

  def run(self ,filepa_socket ,uid_admin=0):
    """Serves until stopped: the control socket on its own threads, and the
    reading loop on this one. uid_admin, a test argument, is the uid the
    control socket takes as the administrator's, root's in use."""
    import Control
    limit__raise()
    self.control = Control.ControlServer(self ,filepa_socket ,uid_admin)
    self.control.start()
    try:
      self.loop()
    finally:
      self.control.close()


def limit__raise():
  """Raises RLIMIT_NOFILE to the system's fs.nr_open: a node holds a
  descriptor for each entry the kernel holds."""
  try:
    with open("/proc/sys/fs/nr_open") as f: limit = int(f.read())
    resource.setrlimit(resource.RLIMIT_NOFILE ,(limit ,limit))
  except (OSError ,ValueError):
    soft ,hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE ,(hard ,hard))
