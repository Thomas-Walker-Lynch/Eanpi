# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Recovery

Finishing or undoing a transfer: after a failure, and after a crash, from
its journal.

A transfer without the commit record is undone: items moved into the stage
are renamed back with RENAME_NOREPLACE, and copies in the stage are deleted.
A transfer with commit is finished from where its last record left it: each
item not yet placed is given its owner and bits in the stage and placed,
then the source items of a move are deleted, and the stage emptied.

Every step can be run again: an item is in exactly one place at any moment,
since each step is a rename, and a step finds what it has to do by looking.
A placement replacing an entry is placed when the entry at its destination
is no longer the one it replaces, which the plan names by its key.
"""

import os ,stat ,errno ,importlib

import Kernel
import Store

Journal = importlib.import_module("Transfer·Journal")
Plan = importlib.import_module("Transfer·Plan")


class Crash(BaseException):
  """Raised by a test's hook to stop a transfer where it stands, with no
  undo, as a power cut would."""


def hook__none(point):
  pass


class Context:

  def __init__(self ,plan ,mount_source ,mount_destination ,journal ,hook=None):
    self.plan = plan
    self.mount_source = mount_source
    self.mount_destination = mount_destination
    self.journal = journal
    self.hook = hook or hook__none
    self.name_stage = plan.request.id.encode()
    self.fd_stage = None

  def stage__open(self ,is__make=False):
    """Opens stage/<id>, making it when asked. Gives None when there is none."""
    if is__make:
      os.mkdir(self.name_stage ,0o700 ,dir_fd=self.mount_destination.fd_stage)
    try:
      self.fd_stage = os.open(self.name_stage ,os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=self.mount_destination.fd_stage)
    except FileNotFoundError:
      self.fd_stage = None
    return self.fd_stage

  def close(self):
    if self.fd_stage is not None:
      os.close(self.fd_stage)
      self.fd_stage = None
    if self.journal is not None: self.journal.close()

  def record(self ,name):
    self.journal.record(name)
    self.hook(name)


def entry__key(fd_root ,path):
  """The key of the entry at path in a store, or None when it is not there."""
  try:
    fd_parent ,name = Store.parent__resolve(fd_root ,path)
  except OSError:
    return None
  try:
    st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
    return (st.st_dev ,st.st_ino)
  except FileNotFoundError:
    return None
  finally:
    os.close(fd_parent)

def is__staged(context ,placement):
  return context.fd_stage is not None and Plan.entry__exists(context.fd_stage ,placement.name__stage())

def is__placed(context ,placement):
  key = entry__key(context.mount_destination.fd_root ,placement.destination)
  if key is None: return False
  if placement.is__replace: return key != placement.key_replaced
  return True


# ----------------------------------------
# steps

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

def own(context ,placement):
  own__tree(context.fd_stage ,placement.name__stage() ,b"" ,placement ,context.plan.owner)

def place(context ,placement):
  if is__placed(context ,placement): return
  if not is__staged(context ,placement):
    raise OSError(errno.ENOENT ,f"placement {placement.index} is neither in the stage nor at {os.fsdecode(placement.destination)}")
  fd_parent ,name = Store.parent__resolve(context.mount_destination.fd_root ,placement.destination)
  try:
    flag = Kernel.RENAME_EXCHANGE if placement.is__replace and entry__key(context.mount_destination.fd_root ,placement.destination) is not None else Kernel.RENAME_NOREPLACE
    Kernel.renameat2(context.fd_stage ,placement.name__stage() ,fd_parent ,name ,flag)
  finally:
    os.close(fd_parent)

def source__delete(context ,path ,key=None):
  """Deletes a source entry and everything below it, when it is still the one the plan names."""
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

def clean(context):
  plan = context.plan
  if plan.request.operation == "move":
    if not plan.is__same_filesystem:
      for placement in plan.list_placement:
        source__delete(context ,placement.source ,placement.key_source)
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
  if context.fd_stage is not None:
    os.close(context.fd_stage)
    context.fd_stage = None
  Store.tree__delete(context.mount_destination.fd_stage ,context.name_stage)
  Journal.directory__fsync(context.mount_destination.fd_stage)


# ----------------------------------------
# undo and finish

def undo(context):
  """Undoes a transfer that has not reached commit: moved items go back from
  the stage, copies are deleted, and the journal is removed."""
  plan = context.plan
  if context.fd_stage is None: context.stage__open()
  if plan.request.operation == "move" and plan.is__same_filesystem and context.fd_stage is not None:
    for placement in plan.list_placement:
      if not is__staged(context ,placement): continue
      fd_parent ,name = Store.parent__resolve(context.mount_source.fd_root ,placement.source)
      try:
        Kernel.renameat2(context.fd_stage ,placement.name__stage() ,fd_parent ,name ,Kernel.RENAME_NOREPLACE)
      finally:
        os.close(fd_parent)
  stage__delete(context)
  if context.journal is not None: context.journal.remove()

def finish(context ,last):
  """Finishes a transfer from its last record, commit or after."""
  plan = context.plan
  if context.fd_stage is None: context.stage__open()
  if last == "commit":
    for placement in plan.list_placement:
      if not is__placed(context ,placement): own(context ,placement)
    for placement in plan.list_placement:
      place(context ,placement)
    context.record("placed")
    last = "placed"
  if last == "placed":
    clean(context)
    context.record("done")
  if context.fd_stage is not None or Plan.entry__exists(context.mount_destination.fd_stage ,context.name_stage):
    stage__delete(context)
  context.journal.remove()


def recover(mount_source ,mount_destination ,id ,hook=None):
  """Recovers the transfer whose journal, named id, is in the destination
  mount's work directory. Returns 'undone' or 'finished', with the plan, or
  ('removed' ,None) for a journal with no plan in it."""
  list_record = Journal.read(mount_destination.fd_journal ,id)
  journal = Journal.open__existing(mount_destination.fd_journal ,id)
  if not list_record or list_record[0].get("record") != "plan":
    journal.remove()
    return "removed" ,None
  plan = Plan.Plan.from_record(list_record[0]["plan"])
  last = list_record[-1]["record"]
  context = Context(plan ,mount_source ,mount_destination ,journal ,hook)
  try:
    if last in ("plan" ,"staged"):
      undo(context)
      return "undone" ,plan
    finish(context ,last)
    return "finished" ,plan
  finally:
    context.close()
