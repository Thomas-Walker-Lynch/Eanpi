# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Fixture

What Eanpi's tests share: a temporary place holding stores and work
directories, mounts made with a ChannelRecord in place of FUSE, a Client
that packs requests as the kernel does and reads the replies, and, for the
tests with a mount, a check for root and /dev/fuse, and children run under
another uid. Not a test: test_all runs only what list_test.txt names.

Ids: the inside owner is the account the tests run under, so the tests that
mount nothing run under any account. The outside ids presented through a
mount are OUTSIDE_UID and OUTSIDE_GID.
"""

import os ,sys ,stat ,errno ,shutil ,tempfile ,subprocess ,importlib

import Mosaic
import Protocol as P
import Mount
import Server

OUTSIDE_UID = 1500
OUTSIDE_GID = 1500
OUTSIDE_OTHER = 1600

def owner():
  return (os.geteuid() ,os.getegid())

def map_uid():
  return [(os.geteuid() ,OUTSIDE_UID ,1)]

def map_gid():
  return [(os.getegid() ,OUTSIDE_GID ,1)]


class Place:
  """A temporary directory, removed by close, holding stores and work
  directories on one file system, and mount points."""

  def __init__(self ,name="Eanpi_test"):
    self.base = tempfile.mkdtemp(prefix=name + "_")
    os.chmod(self.base ,0o755)
    os.mkdir(os.path.join(self.base ,"data") ,0o700)
    self.list_target = []

  def path(self ,*part):
    return os.path.join(self.base ,*part)

  def store__make(self ,name ,mode=0o755):
    path = self.path("data" ,name)
    os.mkdir(path)
    os.chmod(path ,mode)
    return path

  def work__make(self ,name):
    path = self.path("data" ,name)
    os.mkdir(path ,0o700)
    os.chmod(path ,0o700)
    return path

  def target__make(self ,name):
    path = self.path(name)
    os.mkdir(path)
    os.chmod(path ,0o755)
    self.list_target.append(path)
    return path

  def close(self):
    for target in self.list_target:
      subprocess.run(["umount" ,"-l" ,target] ,stdout=subprocess.DEVNULL ,stderr=subprocess.DEVNULL)
    shutil.rmtree(self.base ,ignore_errors=True)


def mount__record(place ,name ,server=None ,owner_inside=None ,outside=None ,is__existing=False):
  """A mount of the store named name, made with a ChannelRecord, and served
  by server when one is given; the store and its work directory are made
  unless is__existing. owner_inside (uid ,gid) defaults to the account the
  test runs under, mapped to outside (uid ,gid), by default OUTSIDE_UID and
  OUTSIDE_GID. Returns (mount ,channel ,store path)."""
  owner_inside = owner_inside or owner()
  outside = outside or (OUTSIDE_UID ,OUTSIDE_GID)
  if is__existing:
    store ,work = place.path("data" ,name) ,place.path("data" ,"work_" + name)
  else:
    store = place.store__make(name)
    work = place.work__make("work_" + name)
    if owner_inside != owner(): os.chown(store ,*owner_inside)
  uid_map = [(owner_inside[0] ,outside[0] ,1)]
  gid_map = [(owner_inside[1] ,outside[1] ,1)]
  channel = Mount.ChannelRecord()
  target = place.path("target_" + name)
  if server is not None:
    server.mount__make(store ,target ,owner_inside ,uid_map ,gid_map ,work ,channel=channel)
    mount = server.mount__find(target)
  else:
    mount = Mount.make(store ,target ,owner_inside ,uid_map ,gid_map ,work ,channel=channel)
  return mount ,channel ,store

def tree__write(root ,dict_entry ,owner_inside=None):
  """Makes entries under root: path -> bytes for a file, None for a
  directory, ('link' ,text) for a symbolic link, ('fifo' ,) for a named
  pipe. Parents first; directories get mode 0755 and files 0644, as under
  umask 022 (the server's umask, which a test process shares, is 0); each
  is given owner_inside when given."""
  for path in sorted(dict_entry):
    value = dict_entry[path]
    full = os.path.join(root ,path)
    if value is None:
      os.mkdir(full)
      os.chmod(full ,0o755)
    elif isinstance(value ,bytes):
      with open(full ,"wb") as f: f.write(value)
      os.chmod(full ,0o644)
    elif value[0] == "link": os.symlink(value[1] ,full)
    elif value[0] == "fifo": os.mkfifo(full ,0o644)
    if owner_inside is not None: os.lchown(full ,*owner_inside)

def tree__read(root):
  """path -> (kind ,content ,mode) of every entry below root: content is a
  file's bytes or a link's text."""
  result = {}
  for directory ,list_directory ,list_file in os.walk(root):
    for name in list_directory + list_file:
      full = os.path.join(directory ,name)
      relative = os.path.relpath(full ,root)
      st = os.lstat(full)
      if stat.S_ISLNK(st.st_mode): result[relative] = ("link" ,os.readlink(full) ,0)
      elif stat.S_ISDIR(st.st_mode): result[relative] = ("directory" ,None ,stat.S_IMODE(st.st_mode))
      elif stat.S_ISREG(st.st_mode):
        with open(full ,"rb") as f: result[relative] = ("file" ,f.read() ,stat.S_IMODE(st.st_mode))
      else: result[relative] = ("other" ,None ,stat.S_IMODE(st.st_mode))
  return result

def root__problem():
  """None when the test runs under root; otherwise why not."""
  return None if os.geteuid() == 0 else "needs root"


class Client:
  """Speaks to a server's dispatch as the kernel would, for one mount."""

  def __init__(self ,server ,mount ,channel ,uid=OUTSIDE_UID ,gid=OUTSIDE_GID):
    self.server = server
    self.mount = mount
    self.channel = channel
    self.uid = uid
    self.gid = gid
    self.unique = 100

  def send(self ,opcode ,nodeid ,field=None ,list_name=() ,data=b"" ,uid=None ,gid=None ,list_forget=()):
    """Hands a request to the dispatch; returns its unique."""
    self.unique += 2
    raw = P.request__pack(
      opcode ,self.unique ,nodeid ,self.uid if uid is None else uid ,self.gid if gid is None else gid ,4242
      ,field ,list_name ,data ,list_forget
    )
    self.server.request__take(self.mount ,raw)
    return self.unique

  def reply(self ,unique):
    """(error ,payload) of the reply to unique, taken from the channel, or None."""
    for i ,raw in enumerate(self.channel.list_reply):
      header ,payload = P.reply__unpack(raw)
      if header["unique"] == unique:
        del self.channel.list_reply[i]
        return -header["error"] ,payload
    return None

  def call(self ,opcode ,nodeid ,**argument):
    """(error ,payload) of a request answered at once."""
    return self.reply(self.send(opcode ,nodeid ,**argument))

  def init(self):
    error ,payload = self.call(P.INIT ,0 ,field=dict(major=7 ,minor=P.MINOR ,max_readahead=65536 ,flags=0xffffffff))
    return error ,P.unpack("init_out" ,payload) if not error else None

  def lookup(self ,parent ,name):
    """(error ,nodeid ,attr)."""
    error ,payload = self.call(P.LOOKUP ,parent ,list_name=[name])
    if error: return error ,None ,None
    entry ,attr = P.entry__unpack(payload)
    return 0 ,entry["nodeid"] ,attr

  def entry(self ,error_payload):
    error ,payload = error_payload
    if error: return error ,None ,None
    entry ,attr = P.entry__unpack(payload)
    return 0 ,entry["nodeid"] ,attr

  def getattr(self ,nodeid):
    error ,payload = self.call(P.GETATTR ,nodeid ,field=dict(getattr_flags=0))
    if error: return error ,None
    return 0 ,P.attr_out__unpack(payload)[1]

  def mkdir(self ,parent ,name ,mode=0o755 ,**argument):
    return self.entry(self.call(P.MKDIR ,parent ,field=dict(mode=mode ,umask=0o022) ,list_name=[name] ,**argument))

  def create(self ,parent ,name ,mode=0o644 ,flags=os.O_RDWR ,**argument):
    """(error ,nodeid ,attr ,fh)."""
    error ,payload = self.call(P.CREATE ,parent ,field=dict(flags=flags | os.O_CREAT ,mode=stat.S_IFREG | mode ,umask=0o022) ,list_name=[name] ,**argument)
    if error: return error ,None ,None ,None
    entry ,attr = P.entry__unpack(payload)
    open_out = P.unpack("open_out" ,payload ,P.size("entry_out") + P.size("attr"))
    return 0 ,entry["nodeid"] ,attr ,open_out["fh"]

  def open(self ,nodeid ,flags=os.O_RDONLY):
    error ,payload = self.call(P.OPEN ,nodeid ,field=dict(flags=flags))
    return error ,(P.unpack("open_out" ,payload)["fh"] if not error else None)

  def write(self ,nodeid ,fh ,data ,offset=0):
    error ,payload = self.call(P.WRITE ,nodeid ,field=dict(fh=fh ,offset=offset) ,data=data)
    return error ,(P.unpack("write_out" ,payload)["size"] if not error else None)

  def read(self ,nodeid ,fh ,size=65536 ,offset=0):
    return self.call(P.READ ,nodeid ,field=dict(fh=fh ,offset=offset ,size=size))

  def release(self ,nodeid ,fh ,is__directory=False):
    return self.call(P.RELEASEDIR if is__directory else P.RELEASE ,nodeid ,field=dict(fh=fh))

  def readdir(self ,nodeid):
    """(error ,list of names), opening, reading and releasing the directory."""
    error ,payload = self.call(P.OPENDIR ,nodeid ,field=dict(flags=os.O_RDONLY))
    if error: return error ,None
    fh = P.unpack("open_out" ,payload)["fh"]
    list_name = []
    offset = 0
    while True:
      error ,payload = self.call(P.READDIR ,nodeid ,field=dict(fh=fh ,offset=offset ,size=4096))
      if error: return error ,None
      list_entry = P.dirent__unpack(payload)
      if not list_entry: break
      list_name += [e[3] for e in list_entry]
      offset = list_entry[-1][1]
    self.release(nodeid ,fh ,True)
    return 0 ,list_name


# ----------------------------------------
# tests with a mount

def mount__problem():
  """None when the tests with a mount can run here; otherwise why not."""
  if os.geteuid() != 0: return "needs root"
  if not os.path.exists("/dev/fuse"): return "needs /dev/fuse"
  return None

def not_run(test_name ,why):
  """Logs that a test was not run, and why; the test then fails."""
  Mosaic.Logger.message(test_name ,f"not run: {why}")
  return False

def child__run(code ,uid=OUTSIDE_UID ,gid=OUTSIDE_GID ,groups=None ,wait=True ,timeout=30 ,is__stdin=False):
  """Runs Python code in a child under uid and gid, umask 022, with its
  output captured. Returns the CompletedProcess, or the Popen when not
  wait; is__stdin gives a Popen a pipe on its stdin."""
  def prepare():
    os.setgroups(groups if groups is not None else [gid])
    os.setgid(gid)
    os.setuid(uid)
    os.umask(0o022)
  argv = [sys.executable ,"-I" ,"-c" ,code]
  if not wait:
    return subprocess.Popen(argv ,preexec_fn=prepare ,stdin=subprocess.PIPE if is__stdin else subprocess.DEVNULL ,stdout=subprocess.PIPE ,stderr=subprocess.PIPE ,text=True)
  return subprocess.run(argv ,preexec_fn=prepare ,stdin=subprocess.DEVNULL ,capture_output=True ,text=True ,timeout=timeout)

def module(name):
  """A module of Eanpi whose name holds a middle dot, such as Transfer·Plan."""
  return importlib.import_module(name)

def all__logged(test_name ,list_condition):
  """True when every condition holds. list_condition is (label ,value)
  pairs; each label whose value is not exactly True is written to the test
  log, so a failure says which condition failed."""
  list_failed = [label for label ,value in list_condition if value is not True]
  for label in list_failed:
    Mosaic.Logger.message(test_name ,f"condition failed: {label}")
  return Mosaic.Quantifier.all([value is True for label ,value in list_condition])


class ServerRunning:
  """A server running its loop and control socket on a thread of this
  process, so a test can give a transfer a hook."""

  def __init__(self ,place ,uid_admin=0):
    """uid_admin is the server's test argument: the uid its control socket
    takes as the administrator's."""
    import threading
    self.place = place
    os.mkdir(place.path("run") ,0o700)
    self.filepa_socket = place.path("run" ,"control.sock")
    self.server = Server.Server()
    self.thread = threading.Thread(target=self.server.run ,args=(self.filepa_socket ,uid_admin) ,daemon=True)
    self.thread.start()
    import time
    for i in range(100):
      if os.path.exists(self.filepa_socket) and self.server.thread_reader is not None: break
      time.sleep(0.02)

  def mount(self ,name ,owner_inside ,outside ,mode=0o755):
    """Mounts a new store named name through FUSE. Returns (target ,store)."""
    store = self.place.store__make(name ,mode)
    os.chown(store ,*owner_inside)
    work = self.place.work__make("work_" + name)
    target = self.place.target__make("mount_" + name)
    self.server.mount__make(store ,target ,owner_inside ,[(owner_inside[0] ,outside[0] ,1)] ,[(owner_inside[1] ,outside[1] ,1)] ,work)
    return target ,store

  def stop(self):
    try:
      self.server.stop(is__wait=True)
    except OSError:
      pass
    self.thread.join(10)

def transfer__thread(server ,request ,hook=None):
  """Runs a transfer on a thread of its own. Returns (thread ,box); box
  holds the result, or the exception, once the thread ends."""
  import threading
  box = {}
  def run():
    try:
      box["result"] = server.transfer(request ,hook)
    except BaseException as e:
      box["error"] = e
  thread = threading.Thread(target=run ,daemon=True)
  thread.start()
  return thread ,box

def hook__pause(point_pause):
  """(hook ,reached ,go): the hook waits at point_pause, after setting
  reached, until go is set."""
  import threading
  reached = threading.Event()
  go = threading.Event()
  def hook(point):
    if point == point_pause:
      reached.set()
      go.wait(60)
  return hook ,reached ,go

def wait__held(server ,count ,timeout=10):
  """Waits until the server holds at least count requests. Returns whether it did."""
  import time
  end = time.time() + timeout
  while time.time() < end:
    if server.hold.count__held() >= count: return True
    time.sleep(0.05)
  return False


# ----------------------------------------
# what the planner reads, given otherwise

class Altered:
  """A stat or statx result with some fields given otherwise."""
  def __init__(self ,base ,**dict_field):
    self._base = base
    self._dict_field = dict_field
  def __getattr__(self ,name):
    if name in self._dict_field: return self._dict_field[name]
    return getattr(self._base ,name)
  def is__immutable(self):
    import Kernel
    return bool(self.attributes & Kernel.STATX_ATTR_IMMUTABLE)
  def is__append_only(self):
    import Kernel
    return bool(self.attributes & Kernel.STATX_ATTR_APPEND)

def observe__make(stat=None ,statx=None ,directory=None ,statvfs=None ,is__same_filesystem=None):
  """An Observe for Transfer·Plan.make that answers as the system does,
  except: stat and statx map an entry's path in its store to the fields
  given otherwise; directory maps a directory's path to the fields of its
  stat given otherwise, when seen as a directory above an item or the
  destination; statvfs gives the fields of the destination's statvfs; and
  is__same_filesystem, when not None, says whether the stores share a
  file system."""
  Plan = module("Transfer·Plan")
  stat = stat or {}
  statx = statx or {}
  directory = directory or {}
  class ObserveTest(Plan.Observe):
    def stat(self ,fd_parent ,name ,path):
      st = Plan.Observe.stat(self ,fd_parent ,name ,path)
      return Altered(st ,**stat[os.fsdecode(path)]) if os.fsdecode(path) in stat else st
    def statx(self ,fd_parent ,name ,path):
      sx = Plan.Observe.statx(self ,fd_parent ,name ,path)
      return Altered(sx ,**statx[os.fsdecode(path)]) if os.fsdecode(path) in statx else sx
    def stat_directory(self ,fd_root ,path):
      st = Plan.Observe.stat_directory(self ,fd_root ,path)
      dict_field = directory.get(os.fsdecode(path))
      if dict_field is None and os.fsdecode(path) in stat: dict_field = stat[os.fsdecode(path)]
      return Altered(st ,**dict_field) if dict_field else st
    def statvfs(self ,fd ,path):
      s = Plan.Observe.statvfs(self ,fd ,path)
      return Altered(s ,**statvfs) if statvfs else s
    def is__same_filesystem(self ,mount_source ,mount_destination):
      if is__same_filesystem is None: return Plan.Observe.is__same_filesystem(self ,mount_source ,mount_destination)
      return is__same_filesystem
  return ObserveTest()
