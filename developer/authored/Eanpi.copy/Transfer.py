# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer

The group transfer: a move or copy of a group of items, from one or more
directories of one source mount, into a directory of a destination mount,
made as one atomic operation.

A transfer, holding the server's transfer lock:
  1. takes a wide hold on its source and destination mounts, so that nothing
     in either changes while it decides;
  2. makes its plan (Transfer·Plan), and is refused, placing nothing, when a
     check fails;
  3. narrows the hold to the plan's hold set, releasing the held requests
     that do not touch it; the hold lasts until the transfer is done or
     undone;
  4. records the plan in the storage records, the destination's first
     (Transfer·Record), and stages each item: a move within one file system
     renames it into the stage, a copy, or a move between file systems,
     copies it there, durably; records staged;
  5. gives each staged item its owner and bits, and renames it into the
     destination: with RENAME_NOREPLACE where the name is free, with
     RENAME_EXCHANGE where it replaces an entry, which carries the replaced
     entry into the stage in the same step; records placed;
  6. records committed, the point of no return, then deletes the sources of
     a move between file systems, the entries replaced, and the stage;
     records finished;
  7. marks removed each node whose entry left its mount, and ends the hold,
     releasing the held requests in the order they arrived.

A failure or a cancel before committed undoes what was done; after it, the
transfer is finished. Either way the hold is released last. The transfer
works on the stores through its own descriptors, never through a mount.

hook, for tests, is called at hold_wide and hold_narrow, after each record,
and after each step of each placement. A hook raising Transfer·Recovery.Crash
stops the transfer where it stands, leaving the records for recovery.
"""

import os ,stat ,errno ,importlib ,traceback

import Kernel
import Store

Plan = importlib.import_module("Transfer·Plan")
Record = importlib.import_module("Transfer·Record")
Recovery = importlib.import_module("Transfer·Recovery")

Request = Plan.Request
Crash = Recovery.Crash
Cancelled = Recovery.Cancelled


class Result:

  def __init__(self ,outcome ,plan=None ,error=None ,message="" ,trace=""):
    self.outcome = outcome          # done, refused, cancelled or error
    self.plan = plan
    self.error = error              # an errno name, for outcome error
    self.message = message
    self.trace = trace              # the traceback of a failure in the server, for its log

  def record(self):
    """The result as the control socket gives it."""
    r = {"status": self.outcome}
    if self.outcome == "error":
      r["error"] = self.error or "EIO"
      r["message"] = self.message
    plan = self.plan
    if plan is not None:
      r["placed"] = [{"source": os.fsdecode(p.source) ,"destination": os.fsdecode(p.destination) ,"replaced": p.is__replace} for p in plan.list_placement] if self.outcome == "done" else []
      r["dropped"] = [os.fsdecode(p) for p in plan.list_dropped]
      r["skipped"] = [os.fsdecode(p) for p in plan.list_skipped + plan.list_same] if self.outcome == "done" else []
      r["link"] = [{"path": os.fsdecode(p) ,"text": os.fsdecode(t) ,"why": w} for p ,t ,w in plan.list_link] if self.outcome == "done" else []
      r["bit"] = [{"path": os.fsdecode(p) ,"bit": b} for p ,b in plan.list_bit] if self.outcome == "done" else []
      r["refusal"] = [x.record() for x in plan.list_refusal]
      r["warning"] = [x.record() for x in plan.list_caution]
    return r


def failure__message(e):
  """Words for a failure in the server itself, one no check foresaw: the
  exception's kind and text, and where the rest is."""
  return f"the server failed: {type(e).__name__}: {e}; the server's log has the traceback"

def hook__call(hook ,point):
  if hook is not None: hook(point)


# ----------------------------------------
# copying into the stage

def xattr__copy(fd_source ,fd_destination):
  """Copies the extended attributes of the user namespace; no other is carried."""
  for name in os.listxattr(fd_source):
    if name.startswith("user."):
      os.setxattr(fd_destination ,name ,os.getxattr(fd_source ,name))

def data__copy(fd_source ,fd_destination ,size):
  """Copies a file's contents: by clone where the file system shares extents,
  and otherwise region by region, keeping holes."""
  try:
    Kernel.clone_file(fd_destination ,fd_source)
    return
  except OSError as e:
    if e.errno not in Kernel.ERRNO_CLONE_UNSUPPORTED: raise
  offset = 0
  while offset < size:
    try:
      start = os.lseek(fd_source ,offset ,os.SEEK_DATA)
    except OSError as e:
      if e.errno == errno.ENXIO: break
      raise
    end = os.lseek(fd_source ,start ,os.SEEK_HOLE)
    at = start
    while at < end:
      try:
        count = os.copy_file_range(fd_source ,fd_destination ,end - at ,at ,at)
      except OSError as e:
        if e.errno not in (errno.EXDEV ,errno.EINVAL ,errno.ENOSYS ,errno.EOPNOTSUPP): raise
        chunk = os.pread(fd_source ,min(end - at ,1 << 20) ,at)
        count = os.pwrite(fd_destination ,chunk ,at) if chunk else 0
      if count == 0: break
      at += count
    offset = end
  os.ftruncate(fd_destination ,size)

def entry__copy(context ,fd_source_parent ,name ,fd_destination_parent ,name_destination ,path_stage ,relative ,placement ,dict_link):
  """Copies the source entry name, and everything below it, into the stage,
  giving each entry its owner, mode, times and user attributes, and making
  it durable. A file with several names in the group is linked to its first copy."""
  st = os.stat(name ,dir_fd=fd_source_parent ,follow_symlinks=False)
  uid ,gid = context.plan.owner
  mode = placement.dict_mode.get(relative ,stat.S_IMODE(st.st_mode) & ~(stat.S_ISUID | stat.S_ISGID))
  times = (st.st_atime_ns ,st.st_mtime_ns)
  if stat.S_ISDIR(st.st_mode):
    os.mkdir(name_destination ,0o700 ,dir_fd=fd_destination_parent)
    fd_source = Store.directory__open_child(fd_source_parent ,name)
    fd_destination = Store.directory__open_child(fd_destination_parent ,name_destination)
    try:
      for child in sorted(os.fsencode(n) for n in os.listdir(fd_source)):
        entry__copy(context ,fd_source ,child ,fd_destination ,child ,path_stage + b"/" + child ,Plan.path__join(relative ,child) ,placement ,dict_link)
      xattr__copy(fd_source ,fd_destination)
      os.fchown(fd_destination ,uid ,gid)
      os.fchmod(fd_destination ,mode)
      os.utime(fd_destination ,ns=times)
      os.fsync(fd_destination)
    finally:
      os.close(fd_source)
      os.close(fd_destination)
    return
  if stat.S_ISLNK(st.st_mode):
    os.symlink(os.readlink(name ,dir_fd=fd_source_parent) ,name_destination ,dir_fd=fd_destination_parent)
    os.chown(name_destination ,uid ,gid ,dir_fd=fd_destination_parent ,follow_symlinks=False)
    os.utime(name_destination ,ns=times ,dir_fd=fd_destination_parent ,follow_symlinks=False)
    return
  if not stat.S_ISREG(st.st_mode):
    raise OSError(errno.EINVAL ,f"not copied, a special file: {os.fsdecode(path_stage)}")
  key = (st.st_dev ,st.st_ino)
  if st.st_nlink > 1 and key in dict_link:
    os.link(dict_link[key] ,path_stage ,src_dir_fd=context.fd_stage ,dst_dir_fd=context.fd_stage ,follow_symlinks=False)
    return
  fd_source = os.open(name ,os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=fd_source_parent)
  try:
    fd_destination = os.open(name_destination ,os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC ,0o600 ,dir_fd=fd_destination_parent)
    try:
      data__copy(fd_source ,fd_destination ,st.st_size)
      xattr__copy(fd_source ,fd_destination)
      os.fchown(fd_destination ,uid ,gid)
      os.fchmod(fd_destination ,mode)
      os.utime(fd_destination ,ns=times)
      os.fsync(fd_destination)
    finally:
      os.close(fd_destination)
  finally:
    os.close(fd_source)
  if st.st_nlink > 1: dict_link[key] = path_stage

def stage(context ,cancel):
  """Puts each item in the stage: by rename for a move within one file
  system, otherwise by copy. An item already staged is passed over."""
  plan = context.plan
  dict_link = {}
  for placement in plan.list_placement:
    if cancel is not None and cancel.is_set(): raise Cancelled()
    if not Recovery.is__item_staged(context ,placement):
      fd_parent ,name = Store.parent__resolve(context.mount_source.fd_root ,placement.source)
      try:
        if context.is__move_rename():
          Kernel.renameat2(fd_parent ,name ,context.fd_stage ,placement.name__stage() ,Kernel.RENAME_NOREPLACE)
        else:
          entry__copy(context ,fd_parent ,name ,context.fd_stage ,placement.name__stage() ,placement.name__stage() ,b"" ,placement ,dict_link)
      finally:
        os.close(fd_parent)
    context.point(f"stage {placement.index}")
  Record.directory__fsync(context.fd_stage)
  Record.directory__fsync(context.mount_destination.fd_stage)
  if not context.is__move_rename(): Record.directory__fsync(context.mount_source.fd_root)


# ----------------------------------------
# what the server holds

def attached__snapshot(list_mount):
  """key -> [(mount point ,thread id ,uid)] for every handle of the mounts.
  Run on the reading thread."""
  result = {}
  for mount in list_mount:
    for handle in mount.handle_table.list__handle():
      result.setdefault(handle.node.key ,[]).append((mount.target ,handle.pid ,handle.uid))
  return result

def set__key_gone(fd_root ,list_entry):
  """The keys of entries no longer at their paths in a store."""
  result = set()
  for path ,key in list_entry:
    if Recovery.entry__key(fd_root ,path) != tuple(key): result.add(tuple(key))
  return result

def node__remove(plan ,mount_source ,mount_destination):
  """Marks removed the nodes of entries that left their mount. Run on the
  reading thread, before the hold ends."""
  if mount_destination is not None:
    gone = set__key_gone(mount_destination.fd_root ,plan.list_entry_destination)
    mount_destination.node_table.remove__key(gone)
  if mount_source is not None and mount_source is not mount_destination:
    gone = set__key_gone(mount_source.fd_root ,plan.list_entry_source)
    mount_source.node_table.remove__key(gone)


# ----------------------------------------
# the transfer

def record__list(mount_source ,mount_destination):
  """The storage records a transfer between two mounts writes: the
  destination storage's, then the source storage's when it is another."""
  list_record = [Record.open(mount_destination.filep_record)]
  if mount_source.storage != mount_destination.storage:
    try:
      list_record.append(Record.open(mount_source.filep_record))
    except BaseException:
      list_record[0].close()
      raise
  return list_record

def work(server ,plan ,mount_source ,mount_destination ,hook ,cancel):
  """Carries out a plan. Returns the outcome: done or cancelled."""
  list_record = record__list(mount_source ,mount_destination)
  try:
    for record in list_record:
      if record.is__recorded(plan.request.id):
        raise OSError(errno.EEXIST ,f"transfer id {plan.request.id} is in the record of {record.filep} already")
    part = "both" if len(list_record) == 1 else None
    list_part = [part] if part else ["destination" ,"source"]
    for record ,p in zip(list_record ,list_part):
      record.plan__write(plan ,p ,mount_source.storage ,mount_destination.storage)
    context = Recovery.Context(plan ,mount_source ,mount_destination ,list_record ,hook)
    try:
      context.point("planned")
      try:
        context.stage__open(is__make=True)
        stage(context ,cancel)
        context.state__set("staged")
        Recovery.place__all(context ,cancel)
        context.state__set("placed")
        if cancel is not None and cancel.is_set(): raise Cancelled()
        context.state__set("committed")
      except Crash:
        raise
      except Cancelled:
        Recovery.undo(context)
        return "cancelled"
      except BaseException:
        try:
          Recovery.undo(context)
        except Crash:
          raise
        except BaseException:
          pass
        raise
      Recovery.finish(context)
      return "done"
    finally:
      context.close()
  finally:
    for record in list_record: record.close()

def run(server ,request ,hook=None ,observe=None):
  """Makes the transfer request, on the server's mounts. Returns a Result.
  observe, a test argument, is the Observe the plan reads the system
  through; see Transfer·Plan."""
  import threading
  with server.lock_transfer:
    mount_source = server.mount__find(request.source)
    mount_destination = server.mount__find(request.destination)
    for target ,mount in ((request.source ,mount_source) ,(request.destination ,mount_destination)):
      if mount is None:
        return Result("error" ,error="ENOENT" ,message=f"no Eanpi mount at {os.fsdecode(target)}")
    list_mount = [mount_source] if mount_source is mount_destination else [mount_source ,mount_destination]
    cancel = threading.Event()
    server.transfer_running = {"id": request.id ,"cancel": cancel ,"list_mount": list_mount}
    plan = None
    try:
      server.hold__wide(list_mount)
      try:
        hook__call(hook ,"hold_wide")
        dict_attached = server.on_reader(attached__snapshot ,list_mount)
        plan = Plan.make(mount_source ,mount_destination ,request ,dict_attached ,observe)
        if plan.is__refused(): return Result("refused" ,plan)
        server.hold__narrow({m: plan.set_key_hold for m in list_mount})
        hook__call(hook ,"hold_narrow")
        if cancel.is_set(): return Result("cancelled" ,plan)
        outcome = work(server ,plan ,mount_source ,mount_destination ,hook ,cancel)
        server.on_reader(node__remove ,plan ,mount_source ,mount_destination)
        return Result(outcome ,plan)
      except Crash:
        raise
      except OSError as e:
        return Result("error" ,plan ,errno.errorcode.get(e.errno ,"EIO") ,str(e))
      except Exception as e:
        return Result("error" ,plan ,"EIO" ,failure__message(e) ,traceback.format_exc())
      finally:
        server.hold__end()
    finally:
      server.transfer_running = None


# ----------------------------------------
# recovery, when a mount is made

def recovery__mount(server ,mount):
  """Recovers each open transfer in the record of a mount's storage that
  involves the mount's store, before the mount is served. One that needs a
  store not yet mounted waits; one that cannot be decided alone waits for a
  person. Returns (list of lines for the log ,list of ids waiting for a
  person). Run under the transfer lock."""
  list_line = []
  list_waiting = []
  with Record.open(mount.filep_record) as record:
    list_id = [id for id in record.list__open() if mount.store in (bytes(record.row(id)["store_source"]) ,bytes(record.row(id)["store_destination"]))]
  for id in list_id:
    line ,outcome = recovery__one(server ,mount ,id ,hook=server.hook_recovery)
    list_line.append(line)
    if outcome == "waiting_person": list_waiting.append(id)
  return list_line ,list_waiting

def mount__for(server ,mount ,store ,list_mount_extra=()):
  """The mount of store: mount itself, while it is being made, one reached
  for a person's choice, or one served."""
  if store == mount.store: return mount
  for m in list_mount_extra:
    if m.store == store: return m
  return server.mount__find_store(store)

def recovery__one(server ,mount ,id ,choice=None ,hook=None ,list_mount_extra=()):
  """Recovers one transfer, or carries out a person's choice for it. Returns
  (line ,outcome)."""
  with Record.open(mount.filep_record) as record:
    row = record.row(id)
    plan = record.plan__read(id)
  store_source ,store_destination = bytes(row["store_source"]) ,bytes(row["store_destination"])
  mount_source = mount__for(server ,mount ,store_source ,list_mount_extra)
  mount_destination = mount__for(server ,mount ,store_destination ,list_mount_extra)
  missing = [s for s ,m in ((store_source ,mount_source) ,(store_destination ,mount_destination)) if m is None]
  if missing:
    entry = (mount.store ,id ,missing)
    if entry not in server.list_recovery_pending: server.list_recovery_pending.append(entry)
    return f"{id}: waits for store {', '.join(os.fsdecode(s) for s in missing)} to be mounted" ,"waiting_store"
  list_record = record__list(mount_source ,mount_destination)
  try:
    list_state = [r.state(id) for r in list_record]
    if any(s in ("undone" ,"kept") for s in list_state if s):
      state = next(s for s in list_state if s in ("undone" ,"kept"))
    else:
      state = max((s for s in list_state if s in Recovery.ORDER) ,key=lambda s: Recovery.ORDER[s] ,default=None)
    if state is None or state in ("undone" ,"kept" ,"finished"):
      for r ,s in zip(list_record ,list_state):
        if s is not None and s != state and state is not None and s in Record.STATE_OPEN: r.state__set(id ,state ,"brought into line with the other storage")
      return f"{id}: {state or 'not recorded'}" ,state or "absent"
    list_served = [m for m in (mount_source ,mount_destination) if m in server.list_mount]
    list_served = list(dict.fromkeys(list_served))
    if list_served: server.hold__wide(list_served)
    try:
      context = Recovery.Context(plan ,mount_source ,mount_destination ,list_record ,hook)
      try:
        continuity = getattr(mount ,"continuity" ,"new")
        outcome = Recovery.recover(context ,state ,continuity ,choice)
      finally:
        context.close()
      if list_served and outcome != "waiting_person":
        server.on_reader(node__remove ,plan ,mount_source if mount_source in server.list_mount else None ,mount_destination if mount_destination in server.list_mount else None)
    finally:
      if list_served: server.hold__end()
    return f"{id}: {outcome}" ,outcome
  finally:
    for r in list_record: r.close()

def recovery__retry(server):
  """Retries each recovery that waited for a store, now that another is mounted."""
  list_line = []
  for entry in list(server.list_recovery_pending):
    store ,id ,need = entry
    mount = server.mount__find_store(store)
    if mount is None or any(server.mount__find_store(s) is None for s in need): continue
    server.list_recovery_pending.remove(entry)
    line ,outcome = recovery__one(server ,mount ,id)
    list_line.append(line)
  return list_line
