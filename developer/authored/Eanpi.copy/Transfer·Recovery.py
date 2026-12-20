# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Recovery

The steps of a transfer's work and of its undoing, and recovery after an
interruption, from the storage records (Transfer·Record).

The work has three phases: stage, place, finish. Before the record
committed, the point of no return, nothing has been deleted, so every step
can be undone: an exchange by the same exchange, a rename into the
destination by a rename back to the stage, a rename into the stage by a
rename back to the source; owners and modes given an item moved within one
file system are set back from the plan's facts; copies in the stage are
deleted. After committed the transfer only deletes. Every step sets a state
rather than changing one, and finds whether it is made by looking at the
entry it acts on, by its key, so a step interrupted is made again without
harm, during the work and during recovery alike.

Recovery verifies before it acts: each entry is looked for where the record
says it can be, and compared with the plan's fact of it, by kind, size and
modification time, and by key where the transfer keeps the inode. When the
disk agrees, recovery undoes a transfer short of committed and finishes one
at or past it. When it does not, the transfer waits for a person, who
chooses complete, rollback or keep.
"""

import os ,stat ,errno ,importlib

import Kernel
import Store

Plan = importlib.import_module("Transfer·Plan")
Record = importlib.import_module("Transfer·Record")

CHOICE = ("complete" ,"rollback" ,"keep")
ORDER = {"planned": 0 ,"staged": 1 ,"placed": 2 ,"committed": 3 ,"finished": 4}


class Crash(BaseException):
  """Raised by a test's hook to stop a transfer where it stands, with no
  undo, as a power cut would."""

class Cancelled(Exception):
  pass

class Refused(Exception):
  """A person's choice that cannot be carried out."""


def hook__none(point):
  pass


class Context:
  """A transfer being worked on: its plan, its mounts, and the records of the
  storages it involves, the destination's first."""

  def __init__(self ,plan ,mount_source ,mount_destination ,list_record ,hook=None):
    self.plan = plan
    self.mount_source = mount_source
    self.mount_destination = mount_destination
    self.list_record = list_record
    self.hook = hook or hook__none
    self.name_stage = plan.request.id.encode()
    self.fd_stage = None
    self.dict_fact = {(f.side ,f.path): f for f in plan.list_fact}

  def stage__open(self ,is__make=False):
    """Opens stage/<id>, making it when asked. Gives None when there is none."""
    if is__make:
      try:
        os.mkdir(self.name_stage ,0o700 ,dir_fd=self.mount_destination.fd_stage)
      except FileExistsError:
        pass
    try:
      self.fd_stage = os.open(self.name_stage ,os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=self.mount_destination.fd_stage)
    except FileNotFoundError:
      self.fd_stage = None
    return self.fd_stage

  def close(self):
    if self.fd_stage is not None:
      os.close(self.fd_stage)
      self.fd_stage = None

  def state__set(self ,state ,detail=""):
    """Records a state in each storage record, the destination's first, so a
    source is never told more than its destination."""
    for i ,record in enumerate(self.list_record):
      record.state__set(self.plan.request.id ,state ,detail)
      if i == 0 and len(self.list_record) > 1: self.hook(state + " destination")
    self.hook(state)

  def point(self ,name):
    self.hook(name)

  def is__move_rename(self):
    return self.plan.request.operation == "move" and self.plan.is__same_filesystem


# ----------------------------------------
# looking

def entry__stat(fd_root ,path):
  """The lstat of the entry at path in a store, or None when it is not there."""
  try:
    fd_parent ,name = Store.parent__resolve(fd_root ,path)
  except OSError:
    return None
  try:
    return os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
  except FileNotFoundError:
    return None
  finally:
    os.close(fd_parent)

def entry__key(fd_root ,path):
  st = entry__stat(fd_root ,path)
  return None if st is None else (st.st_dev ,st.st_ino)

def stage__stat(context ,placement):
  if context.fd_stage is None: return None
  try:
    return os.stat(placement.name__stage() ,dir_fd=context.fd_stage ,follow_symlinks=False)
  except FileNotFoundError:
    return None

def is__placed(context ,placement):
  """True when the item, not the entry it replaces, is at the destination."""
  st = entry__stat(context.mount_destination.fd_root ,placement.destination)
  if st is None: return False
  key = (st.st_dev ,st.st_ino)
  if context.is__move_rename(): return key == placement.key_source
  if placement.is__replace: return key != placement.key_replaced
  return True

def is__item_staged(context ,placement):
  """True when the stage name holds the item, not a replaced entry."""
  st = stage__stat(context ,placement)
  if st is None: return False
  key = (st.st_dev ,st.st_ino)
  if context.is__move_rename(): return key == placement.key_source
  return key != placement.key_replaced


# ----------------------------------------
# steps of the work

def own__tree(fd_parent ,name ,relative ,placement ,owner):
  """Gives every entry from name down the destination's owner and its mode
  from the plan."""
  st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
  os.chown(name ,owner[0] ,owner[1] ,dir_fd=fd_parent ,follow_symlinks=False)
  if stat.S_ISLNK(st.st_mode): return
  mode = placement.dict_mode.get(relative)
  if mode is None:
    mode = stat.S_IMODE(st.st_mode) & ~stat.S_ISUID
    if not stat.S_ISDIR(st.st_mode): mode &= ~stat.S_ISGID
  fd = Store.entry__open(fd_parent ,name)
  try:
    os.chmod(Store.path__proc(fd) ,mode)
  finally:
    os.close(fd)
  if stat.S_ISDIR(st.st_mode):
    fd_directory = Store.directory__open_child(fd_parent ,name)
    try:
      for child in sorted(os.fsencode(n) for n in os.listdir(fd_directory)):
        own__tree(fd_directory ,child ,Plan.path__join(relative ,child) ,placement ,owner)
    finally:
      os.close(fd_directory)

def restore__tree(context ,fd_parent ,name ,path_source):
  """Gives every entry from name down the owner, group and mode the plan
  recorded of it at the source, undoing own__tree."""
  fact = context.dict_fact.get(("source" ,path_source))
  st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
  if fact is not None:
    os.chown(name ,fact.uid ,fact.gid ,dir_fd=fd_parent ,follow_symlinks=False)
    if not stat.S_ISLNK(st.st_mode):
      fd = Store.entry__open(fd_parent ,name)
      try:
        os.chmod(Store.path__proc(fd) ,stat.S_IMODE(fact.mode))
      finally:
        os.close(fd)
  if stat.S_ISDIR(st.st_mode):
    fd_directory = Store.directory__open_child(fd_parent ,name)
    try:
      for child in sorted(os.fsencode(n) for n in os.listdir(fd_directory)):
        restore__tree(context ,fd_directory ,child ,path_source + b"/" + child)
    finally:
      os.close(fd_directory)

def own(context ,placement):
  if is__item_staged(context ,placement):
    own__tree(context.fd_stage ,placement.name__stage() ,b"" ,placement ,context.plan.owner)

def place(context ,placement):
  """Renames the item from the stage into the destination: an exchange where
  it replaces an entry, which carries that entry into the stage."""
  if is__placed(context ,placement): return
  if not is__item_staged(context ,placement):
    raise OSError(errno.ENOENT ,f"placement {placement.index} is neither in the stage nor at {os.fsdecode(placement.destination)}")
  fd_parent ,name = Store.parent__resolve(context.mount_destination.fd_root ,placement.destination)
  try:
    is__there = entry__key(context.mount_destination.fd_root ,placement.destination) is not None
    flag = Kernel.RENAME_EXCHANGE if placement.is__replace and is__there else Kernel.RENAME_NOREPLACE
    Kernel.renameat2(context.fd_stage ,placement.name__stage() ,fd_parent ,name ,flag)
  finally:
    os.close(fd_parent)

def place__all(context ,cancel=None):
  for placement in context.plan.list_placement:
    if cancel is not None and cancel.is_set(): raise Cancelled()
    if not is__placed(context ,placement):
      own(context ,placement)
      context.point(f"own {placement.index}")
      place(context ,placement)
    context.point(f"place {placement.index}")
  Record.directory__fsync(context.fd_stage)

def source__delete(context ,path ,key=None):
  """Deletes a source entry and everything below it, when it is still the one
  the plan names."""
  try:
    fd_parent ,name = Store.parent__resolve(context.mount_source.fd_root ,path)
  except FileNotFoundError:
    return
  try:
    try:
      st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
    except FileNotFoundError:
      return
    if key is not None and (st.st_dev ,st.st_ino) != tuple(key): return
    Store.tree__delete(fd_parent ,name)
  finally:
    os.close(fd_parent)

def finish__delete(context):
  """After committed: deletes the sources of a move between file systems, the
  links a move found already at the destination, the source directories a
  merge emptied, and the stage, with the entries replaced in it."""
  plan = context.plan
  if plan.request.operation == "move":
    if not plan.is__same_filesystem:
      for placement in plan.list_placement:
        source__delete(context ,placement.source ,placement.key_source)
        context.point(f"delete {placement.index}")
    for path in plan.list_same:
      source__delete(context ,path)
    for path in sorted(plan.list_directory_merged ,key=len ,reverse=True):
      try:
        fd_parent ,name = Store.parent__resolve(context.mount_source.fd_root ,path)
      except OSError:
        continue
      try:
        os.rmdir(name ,dir_fd=fd_parent)
      except OSError as e:
        if e.errno not in (errno.ENOTEMPTY ,errno.EEXIST ,errno.ENOENT): raise
      finally:
        os.close(fd_parent)
  stage__delete(context)

def stage__delete(context):
  context.close()
  Store.tree__delete(context.mount_destination.fd_stage ,context.name_stage)
  Record.directory__fsync(context.mount_destination.fd_stage)


# ----------------------------------------
# undo, finish, complete

def undo(context):
  """Undoes a transfer short of committed: each placement is taken back into
  the stage, in the reverse order; for a move within one file system each
  item is given back its owners and modes and renamed back to its source;
  the stage, with any copy in it, is deleted."""
  plan = context.plan
  if context.fd_stage is None: context.stage__open()
  for placement in reversed(plan.list_placement):
    if context.fd_stage is None: break
    if is__placed(context ,placement):
      fd_parent ,name = Store.parent__resolve(context.mount_destination.fd_root ,placement.destination)
      try:
        flag = Kernel.RENAME_EXCHANGE if placement.is__replace and stage__stat(context ,placement) is not None else Kernel.RENAME_NOREPLACE
        Kernel.renameat2(fd_parent ,name ,context.fd_stage ,placement.name__stage() ,flag)
      finally:
        os.close(fd_parent)
    context.point(f"unplace {placement.index}")
  if context.is__move_rename() and context.fd_stage is not None:
    for placement in plan.list_placement:
      if is__item_staged(context ,placement):
        restore__tree(context ,context.fd_stage ,placement.name__stage() ,placement.source)
        fd_parent ,name = Store.parent__resolve(context.mount_source.fd_root ,placement.source)
        try:
          Kernel.renameat2(context.fd_stage ,placement.name__stage() ,fd_parent ,name ,Kernel.RENAME_NOREPLACE)
        finally:
          os.close(fd_parent)
      context.point(f"unstage {placement.index}")
  stage__delete(context)
  context.state__set("undone")

def finish(context):
  """Finishes a transfer at committed."""
  if context.fd_stage is None: context.stage__open()
  finish__delete(context)
  context.state__set("finished")

def complete(context ,state):
  """Takes a transfer from state to finished: what is not placed is placed,
  committed is recorded, and the transfer is finished."""
  if ORDER[state] < ORDER["committed"]:
    if context.fd_stage is None: context.stage__open()
    for placement in context.plan.list_placement:
      if not is__placed(context ,placement) and not is__item_staged(context ,placement):
        raise Refused(f"placement {placement.index} is neither staged nor placed, so the transfer cannot be completed")
    place__all(context)
    if state != "placed": context.state__set("placed")
    context.state__set("committed")
  finish(context)


# ----------------------------------------
# keep

def name__recovered(fd_parent ,name ,id):
  """The first free name of the form '<stem> (recovered <id>)<extension>',
  numbered after the first."""
  stem ,extension = Plan.name__split_extension(name)
  n = 1
  while True:
    tag = f" (recovered {id})" if n == 1 else f" (recovered {id} {n})"
    candidate = stem + tag.encode() + extension
    if not Plan.entry__exists(fd_parent ,candidate): return candidate
    n += 1

def keep(context):
  """Loses nothing and overwrites nothing: a staged item of a move within one
  file system goes back to its source, under a recovered name when its name
  is taken; any other staged item goes to the destination under a recovered
  name; an entry replaced, found in the stage, goes back to the destination,
  under a recovered name when its name is taken. Sources stay."""
  plan = context.plan
  id = plan.request.id
  if context.fd_stage is None: context.stage__open()
  for placement in plan.list_placement:
    st = stage__stat(context ,placement)
    if st is None: continue
    key = (st.st_dev ,st.st_ino)
    if placement.is__replace and key == placement.key_replaced:
      root ,path ,is__restore = context.mount_destination.fd_root ,placement.destination ,False
    elif context.is__move_rename():
      root ,path ,is__restore = context.mount_source.fd_root ,placement.source ,True
    else:
      root ,path ,is__restore = context.mount_destination.fd_root ,placement.destination ,False
    fd_parent ,name = Store.parent__resolve(root ,path)
    try:
      if Plan.entry__exists(fd_parent ,name): name = name__recovered(fd_parent ,name ,id)
      if is__restore:
        restore__tree(context ,context.fd_stage ,placement.name__stage() ,placement.source)
      elif not (placement.is__replace and key == placement.key_replaced):
        own__tree(context.fd_stage ,placement.name__stage() ,b"" ,placement ,plan.owner)
      Kernel.renameat2(context.fd_stage ,placement.name__stage() ,fd_parent ,name ,Kernel.RENAME_NOREPLACE)
    finally:
      os.close(fd_parent)
  stage__delete(context)
  context.state__set("kept")


# ----------------------------------------
# verifying

def tree__check(context ,fd_root ,path_found ,side ,path_fact ,is__same_inode ,list_problem):
  """Compares the tree found at path_found with the plan's facts of the tree
  at path_fact on side: each entry is there, of its kind, with its size and
  modification time where those are kept, and with its key when the inode is
  the same one."""
  prefix = path_fact + b"/"
  for (s ,p) ,fact in context.dict_fact.items():
    if s != side or (p != path_fact and not p.startswith(prefix)): continue
    relative = p[len(path_fact):]
    st = entry__stat(fd_root ,path_found + relative)
    where = os.fsdecode(path_found + relative)
    if st is None:
      list_problem.append(f"{where} is missing")
      continue
    if stat.S_IFMT(st.st_mode) != fact.kind:
      list_problem.append(f"{where} is not of the kind it was")
      continue
    if is__same_inode and (st.st_dev ,st.st_ino) != fact.key:
      list_problem.append(f"{where} is another file than it was")
      continue
    if stat.S_ISDIR(st.st_mode): continue
    if stat.S_ISREG(st.st_mode) and st.st_size != fact.size:
      list_problem.append(f"{where} has changed size")
    elif Record.time__record(st.st_mtime_ns) != fact.mtime_ns:
      list_problem.append(f"{where} has been changed")

def verify(context ,state):
  """The problems found comparing the disk with the record: an empty list
  when they agree."""
  plan = context.plan
  list_problem = []
  if context.fd_stage is None: context.stage__open()
  root_source = context.mount_source.fd_root
  root_destination = context.mount_destination.fd_root
  is__rename = context.is__move_rename()
  for placement in plan.list_placement:
    k = placement.index
    # the item
    found = []
    if is__rename:
      if entry__key(root_source ,placement.source) == placement.key_source: found.append(("source" ,root_source ,placement.source))
      if is__item_staged(context ,placement): found.append(("stage" ,None ,None))
      if is__placed(context ,placement): found.append(("destination" ,root_destination ,placement.destination))
      if len(found) != 1:
        list_problem.append(f"item {k}, {os.fsdecode(placement.source)}, is found in {len(found)} places, not one")
        continue
    else:
      if ORDER[state] < ORDER["committed"] or plan.request.operation == "copy":
        if entry__key(root_source ,placement.source) == placement.key_source:
          found.append(("source" ,root_source ,placement.source))
        else:
          list_problem.append(f"item {k}'s source, {os.fsdecode(placement.source)}, is gone or replaced")
      if ORDER[state] >= ORDER["placed"]:
        if is__placed(context ,placement): found.append(("destination" ,root_destination ,placement.destination))
        else: list_problem.append(f"item {k} is not at {os.fsdecode(placement.destination)}")
      elif ORDER[state] >= ORDER["staged"]:
        if is__item_staged(context ,placement) or is__placed(context ,placement):
          found.append(("stage" ,None ,None) if is__item_staged(context ,placement) else ("destination" ,root_destination ,placement.destination))
        else:
          list_problem.append(f"item {k} is neither in the stage nor at {os.fsdecode(placement.destination)}")
    for where ,root ,path in found:
      if where == "stage":
        path_stage = os.path.join(b"/proc/self/fd" ,str(context.fd_stage).encode())
        fd = os.open(path_stage ,os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
          tree__check(context ,fd ,placement.name__stage() ,"source" ,placement.source ,is__rename ,list_problem)
        finally:
          os.close(fd)
      else:
        tree__check(context ,root ,path ,"source" ,placement.source ,is__rename or where == "source" ,list_problem)
    # the entry it replaces
    if placement.is__replace and placement.key_replaced is not None:
      key_destination = entry__key(root_destination ,placement.destination)
      st = stage__stat(context ,placement)
      if key_destination == placement.key_replaced:
        tree__check(context ,root_destination ,placement.destination ,"destination" ,placement.destination ,True ,list_problem)
      elif st is not None and (st.st_dev ,st.st_ino) == placement.key_replaced:
        fd = os.open(os.path.join(b"/proc/self/fd" ,str(context.fd_stage).encode()) ,os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
          tree__check(context ,fd ,placement.name__stage() ,"destination" ,placement.destination ,True ,list_problem)
        finally:
          os.close(fd)
      elif ORDER[state] < ORDER["committed"]:
        list_problem.append(f"the entry item {k} replaces, {os.fsdecode(placement.destination)}, is gone")
  return list_problem


# ----------------------------------------
# recovery

def recover(context ,state ,continuity="new" ,choice=None):
  """Recovers a transfer recorded in state. Without a choice, it decides alone
  when it can, and otherwise records a wait for a person. Returns the outcome:
  undone, finished, kept, or waiting_person. A choice that cannot be carried
  out raises Refused."""
  plan = context.plan
  if choice is None:
    list_problem = verify(context ,state)
    if continuity not in ("new" ,"forward"):
      list_problem.insert(0 ,f"the storage came back {continuity}, so its record describes a past state")
    if list_problem:
      reason = "; ".join(list_problem[:8]) + (f"; and {len(list_problem) - 8} more" if len(list_problem) > 8 else "")
      for record in context.list_record: record.wait__set(plan.request.id ,reason)
      return "waiting_person"
    if ORDER[state] < ORDER["committed"]:
      undo(context)
      return "undone"
    finish(context)
    return "finished"
  if choice not in CHOICE: raise Refused(f"the choice is one of {', '.join(CHOICE)}: {choice!r}")
  for record in context.list_record: record.log__add(plan.request.id ,"choice" ,choice)
  if choice == "rollback":
    if ORDER[state] >= ORDER["committed"]:
      raise Refused("the transfer is committed: something may be deleted already, so it cannot be rolled back")
    undo(context)
    return "undone"
  if choice == "complete":
    complete(context ,state)
    return "finished"
  if ORDER[state] >= ORDER["committed"]:
    finish(context)
    return "finished"
  keep(context)
  return "kept"
