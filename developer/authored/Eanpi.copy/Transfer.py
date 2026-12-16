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
     that do not touch it;
  4. writes the plan to its journal, and stages each item: a move within one
     file system renames it into the stage, a copy, or a move between file
     systems, copies it there, durably; then records staged and commit;
  5. gives each staged item its owner and bits, and renames it into the
     destination: with RENAME_NOREPLACE where the name is free, with
     RENAME_EXCHANGE where it replaces an entry, which carries the replaced
     entry into the stage in the same step; then records placed;
  6. deletes the source items of a move between file systems, and the stage;
     records done, and removes the journal;
  7. marks removed each node whose entry left its mount, and ends the hold,
     releasing the held requests in the order they arrived.

A failure before commit undoes what was done; after it, the transfer is
finished. Either way the hold is released last. The transfer works on the
stores through its own descriptors, never through a mount.

hook, for tests, is called at hold_wide and hold_narrow, and after each
journal record, with its name. A hook raising Transfer·Recovery.Crash stops
the transfer where it stands, leaving the journal for recovery.
"""

import os ,stat ,errno ,importlib

import Kernel
import Store

Plan = importlib.import_module("Transfer·Plan")
Journal = importlib.import_module("Transfer·Journal")
Recovery = importlib.import_module("Transfer·Recovery")

Request = Plan.Request
Crash = Recovery.Crash


class Cancelled(Exception):
  pass


class Result:

  def __init__(self ,outcome ,plan=None ,error=None ,message=""):
    self.outcome = outcome          # done, refused, cancelled or error
    self.plan = plan
    self.error = error              # an errno name, for outcome error
    self.message = message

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
    return r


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
  system, otherwise by copy."""
  plan = context.plan
  dict_link = {}
  for placement in plan.list_placement:
    if cancel is not None and cancel.is_set(): raise Cancelled()
    fd_parent ,name = Store.parent__resolve(context.mount_source.fd_root ,placement.source)
    try:
      if plan.request.operation == "move" and plan.is__same_filesystem:
        Kernel.renameat2(fd_parent ,name ,context.fd_stage ,placement.name__stage() ,Kernel.RENAME_NOREPLACE)
      else:
        entry__copy(context ,fd_parent ,name ,context.fd_stage ,placement.name__stage() ,placement.name__stage() ,b"" ,placement ,dict_link)
    finally:
      os.close(fd_parent)
  Journal.directory__fsync(context.fd_stage)
  Journal.directory__fsync(context.mount_destination.fd_stage)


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

def work(server ,plan ,mount_source ,mount_destination ,hook ,cancel):
  """Carries out a plan. Returns the outcome: done or cancelled."""
  try:
    journal = Journal.make(mount_destination.fd_journal ,plan.request.id ,plan.record())
  except FileExistsError:
    raise OSError(errno.EEXIST ,f"transfer id {plan.request.id} has a journal already, in {os.fsdecode(mount_destination.work)}")
  context = Recovery.Context(plan ,mount_source ,mount_destination ,journal ,hook)
  try:
    hook__call(hook ,"plan")
    try:
      context.stage__open(is__make=True)
      stage(context ,cancel)
      if cancel is not None and cancel.is_set(): raise Cancelled()
      context.record("staged")
      if cancel is not None and cancel.is_set(): raise Cancelled()
      context.record("commit")
    except Crash:
      raise
    except Cancelled:
      Recovery.undo(context)
      return "cancelled"
    except BaseException:
      Recovery.undo(context)
      raise
    Recovery.finish(context ,"commit")
    return "done"
  finally:
    context.close()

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
      finally:
        server.hold__end()
    finally:
      server.transfer_running = None


# ----------------------------------------
# recovery, when a mount is made

def recovery__mount(server ,mount):
  """Recovers each transfer whose journal is in the work directory of a mount
  being made, before it is served. One that needs a store not yet mounted
  waits. Returns a line for each, for the log. Run under the transfer lock."""
  list_line = []
  for id in Journal.list__id(mount.fd_journal):
    list_line.append(recovery__one(server ,mount ,id))
  return list_line

def recovery__one(server ,mount_destination ,id):
  list_record = Journal.read(mount_destination.fd_journal ,id)
  if not list_record or list_record[0].get("record") != "plan":
    outcome ,plan = Recovery.recover(None ,mount_destination ,id)
    return f"{id}: journal without a plan removed"
  plan = Plan.Plan.from_record(list_record[0]["plan"])
  mount_source = mount_destination if plan.store_source == mount_destination.store else server.mount__find_store(plan.store_source)
  if mount_source is None:
    need = [plan.store_source]
    entry = (mount_destination.store ,id ,need)
    if entry not in server.list_recovery_pending: server.list_recovery_pending.append(entry)
    return f"{id}: waits for store {os.fsdecode(plan.store_source)} to be mounted"
  list_served = [m for m in (mount_source ,mount_destination) if m in server.list_mount]
  if list_served: server.hold__wide(list_served)
  try:
    outcome ,plan = Recovery.recover(mount_source ,mount_destination ,id)
    if list_served:
      server.on_reader(node__remove ,plan ,mount_source if mount_source in server.list_mount else None ,mount_destination if mount_destination in server.list_mount else None)
  finally:
    if list_served: server.hold__end()
  return f"{id}: {outcome}"

def recovery__retry(server):
  """Retries each recovery that waited, now that another store is mounted."""
  list_line = []
  for entry in list(server.list_recovery_pending):
    store ,id ,need = entry
    mount_destination = server.mount__find_store(store)
    if mount_destination is None or any(server.mount__find_store(s) is None for s in need): continue
    server.list_recovery_pending.remove(entry)
    list_line.append(recovery__one(server ,mount_destination ,id))
  return list_line
