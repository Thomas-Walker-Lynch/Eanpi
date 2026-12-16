# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox·GuardCheck - the guard's checks of the Sandbox instruction language,
and what the guard and the interpreter both read of the system.

The instructions and their types are in Sandbox·Language.py; their
implementation is in Sandbox·LibraryInstruction.py, which checks again, as
it acts, what is checked here.

The checks, LIST__CHECK, made after the well-formed guard has checked the
journal against the definition:

  language     the values of the literals: a mount point given as an
               absolute path in normal form, and an account name of the
               form eanpi_test_<uid>_<k>
  constraint   the predicates at the top of the guard, Sandbox·Guard.py: the
               account is allowed; it has a sandbox, an absolute path; the
               range of temporary uids lies above the system's accounts;
               each mount point given is mount_<k> directly in the account's
               sandbox; each account named is one of this account's
               temporary accounts by its name
  validity     each mount point given has a mount this gate made for this
               account; each account named exists, with a uid in the range;
               the counts of temporary accounts and of mounts stay within
               count_max__account and count_max__mount
  filesystem   the sandbox and each directory above it are owned by the gate
               invoking account or root and writable by no other account,
               and none is a symbolic link; /dev/fuse exists when the
               journal mounts

A temporary account is known by its name, eanpi_test_<uid>_<k>, where uid
is the gate invoking account's, by a uid in the constraints' range, and by
its comment, Eanpi_Test UTC_<date>_<time>, the time it was made. A mount
this gate made is known in /proc/self/mountinfo by its mount point,
mount_<k> directly in the sandbox, its type, fuse.Eanpi, its source,
Eanpi_Test, and the user_id option, the gate invoking account's uid.
"""

import os ,pwd ,grp ,re ,stat ,time ,datetime

from Journal import has__control ,clean

PREFIX = "eanpi_test_"
SOURCE = "Eanpi_Test"
FILESYSTEM_TYPE = "fuse.Eanpi"
COMMENT = "Eanpi_Test"
AGE_MAX = 24 * 3600   # a temporary account older than this, in seconds, is deleted
RE__ACCOUNT_NAME = re.compile(r"eanpi_test_([0-9]+)_([0-9]+)")
RE__MOUNT_POINT = re.compile(r"mount_([0-9]+)")


# --------------------------------------------------------------------------------
# the gate invoking account

def uid__invoking():
  "the gate invoking account's uid, as the gate recorded it"
  return int(os.environ["MIG__REAL_UID"])

def gid__invoking():
  return int(os.environ["MIG__REAL_GID"])


# --------------------------------------------------------------------------------
# temporary accounts

def name__prefix(uid):
  return f"{PREFIX}{uid}_"

def is__temporary_name(name ,uid):
  "True when name is of the form of one of the temporary accounts of the account with this uid"
  match = RE__ACCOUNT_NAME.fullmatch(name)
  return match is not None and int(match.group(1)) == uid

def comment__now():
  "the comment of a temporary account made now; the account files allow no colon in it"
  return f"{COMMENT} {datetime.datetime.now(datetime.timezone.utc).strftime('UTC_%Y-%m-%d_%H%M%S')}"

def age(entry):
  "seconds since a temporary account was made, by its comment; None when the comment gives no time"
  text = entry.pw_gecos
  if not text.startswith(COMMENT + " UTC_"):
    return None
  try:
    made = datetime.datetime.strptime(text[len(COMMENT) + 5:] ,"%Y-%m-%d_%H%M%S").replace(tzinfo=datetime.timezone.utc)
  except ValueError:
    return None
  return (datetime.datetime.now(datetime.timezone.utc) - made).total_seconds()

def is__stale(entry):
  "True when a temporary account is older than AGE_MAX, or gives no time it was made"
  seconds = age(entry)
  return seconds is None or seconds > AGE_MAX

def list__temporary(uid ,uid_range):
  "the account entries of the temporary accounts of the account with this uid"
  return [e for e in pwd.getpwall() if is__temporary_name(e.pw_name ,uid) and e.pw_uid in uid_range]

def is__uid_free(number):
  "True when no account and no group has this number"
  try:
    pwd.getpwuid(number)
    return False
  except KeyError:
    pass
  try:
    grp.getgrgid(number)
    return False
  except KeyError:
    return True

def is__name_free(name):
  try:
    pwd.getpwnam(name)
    return False
  except KeyError:
    pass
  try:
    grp.getgrnam(name)
    return False
  except KeyError:
    return True


# --------------------------------------------------------------------------------
# mounts

def mountinfo__unescape(text):
  return re.sub(r"\\([0-7]{3})" ,lambda m: chr(int(m.group(1) ,8)) ,text)

def mountinfo__list():
  """Each mount of this process's namespace as a dict: point, type, source and
  option_super, the file system's own options as a list."""
  result = []
  with open("/proc/self/mountinfo" ,encoding="utf-8" ,errors="surrogateescape") as f:
    for line in f:
      field = line.rstrip("\n").split(" ")
      try:
        separator = field.index("-")
      except ValueError:
        continue
      if len(field) < separator + 4:
        continue
      result.append({
        "point": mountinfo__unescape(field[4])
        ,"type": field[separator + 1]
        ,"source": mountinfo__unescape(field[separator + 2])
        ,"option_super": field[separator + 3].split(",")
      })
  return result

def is__gate_mount(entry ,uid ,dirpa__sandbox):
  "True when a mountinfo entry is a mount this gate made for the account with this uid"
  return (
    os.path.dirname(entry["point"]) == dirpa__sandbox
    and RE__MOUNT_POINT.fullmatch(os.path.basename(entry["point"])) is not None
    and entry["type"] == FILESYSTEM_TYPE
    and entry["source"] == SOURCE
    and f"user_id={uid}" in entry["option_super"]
  )

def list__mount_of(uid ,dirpa__sandbox):
  "the mount points of the mounts this gate made for the account, each once"
  result = []
  for entry in mountinfo__list():
    if is__gate_mount(entry ,uid ,dirpa__sandbox) and entry["point"] not in result:
      result.append(entry["point"])
  return result


# --------------------------------------------------------------------------------
# the sandbox

def trusted_owner__problem(st ,uid ,where):
  "None when st is owned by root or the account with this uid and writable by no other account"
  if st.st_uid not in (0 ,uid):
    return f"{where} is owned by uid {st.st_uid}, neither root nor the gate invoking account"
  if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
    return f"{where} is writable by group or other accounts"
  return None

class SandboxError(Exception):
  """The sandbox cannot be used."""

def sandbox__open(dirpa__sandbox ,uid):
  """
  Opens the sandbox, one directory at a time from /, none followed through a
  symbolic link, checking each, the sandbox included, is owned by root or the
  account with this uid and writable by no other account. Returns a
  descriptor of the sandbox, open for reading; work done from it lands in
  the directory checked, whatever is put in place of a name afterwards.
  Raises SandboxError.
  """
  if not (isinstance(dirpa__sandbox ,str) and dirpa__sandbox.startswith("/") and os.path.normpath(dirpa__sandbox) == dirpa__sandbox):
    raise SandboxError(f"the sandbox {clean(repr(dirpa__sandbox))} is not an absolute path in normal form")
  list__part = [part for part in dirpa__sandbox.split("/") if part]
  fd = os.open("/" ,os.O_PATH | os.O_DIRECTORY)
  where = "/"
  try:
    problem = trusted_owner__problem(os.fstat(fd) ,uid ,where)
    if problem: raise SandboxError(problem)
    for i ,part in enumerate(list__part):
      where = os.path.join(where ,part)
      flag = os.O_DIRECTORY | os.O_NOFOLLOW | (os.O_RDONLY if i == len(list__part) - 1 else os.O_PATH)
      try:
        fd_next = os.open(part ,flag ,dir_fd=fd)
      except OSError as error:
        try:
          is__link = stat.S_ISLNK(os.stat(part ,dir_fd=fd ,follow_symlinks=False).st_mode)
        except OSError:
          is__link = False
        raise SandboxError(f"{where} is a symbolic link" if is__link else f"{where}: {error.strerror}")
      os.close(fd)
      fd = fd_next
      problem = trusted_owner__problem(os.fstat(fd) ,uid ,where)
      if problem: raise SandboxError(problem)
    if not list__part:
      raise SandboxError("the sandbox is to be a directory below /")
    return fd
  except BaseException:
    os.close(fd)
    raise

def sandbox__problem(dirpa__sandbox ,uid):
  "None when the sandbox can be used; otherwise why not"
  try:
    os.close(sandbox__open(dirpa__sandbox ,uid))
  except SandboxError as error:
    return str(error)
  return None


# --------------------------------------------------------------------------------
# the guard's checks, each given the instructions as Journal.InstructionView

def literal(view):
  "the values of an instruction's arguments, None for a variable"
  return [argument.value for argument in view.list__argument]

def is__uid_range(value):
  return isinstance(value ,range) and value.step == 1 and len(value) > 0 and value.start >= 1000 and value.stop <= 1 << 31 and 65534 not in value

def check_language(list__instruction_view ,data ,constraint ,gate_invoking_account):
  list__problem = []
  for view in list__instruction_view:
    value = literal(view)
    if view.operation == "sandbox__unmount" and value[0] is not None:
      path = value[0]
      if not path.startswith("/") or has__control(path) or os.path.normpath(path) != path:
        list__problem.append(f"@{view.index} sandbox__unmount: {clean(repr(path))} is not an absolute path in normal form")
    if view.operation in ("account__make_joining" ,"account__stand_in") and value[0] is not None:
      if RE__ACCOUNT_NAME.fullmatch(value[0]) is None:
        list__problem.append(f"@{view.index} {view.operation}: {clean(repr(value[0]))} is not the name of a temporary account")
  return list__problem

def check_constraint(list__instruction_view ,data ,constraint ,gate_invoking_account):
  "constraint is the guard, which holds the predicates; a predicate allows only by answering True"
  if constraint.is__allowed_account(gate_invoking_account) is not True:
    return [f"gate invoking account {clean(repr(gate_invoking_account))} is not allowed to give journals to this gate"]
  dirpa__sandbox = constraint.dirp__sandbox(gate_invoking_account)
  if not (isinstance(dirpa__sandbox ,str) and dirpa__sandbox.startswith("/") and os.path.normpath(dirpa__sandbox) == dirpa__sandbox):
    return [f"the constraints give the account {clean(gate_invoking_account)} no sandbox, an absolute path in normal form"]
  if not is__uid_range(constraint.uid_range__temporary()):
    return ["the constraints' uid_range__temporary is not a range of numbers from 1000 up, short of 65534"]
  uid = uid__invoking()
  list__problem = []
  for view in list__instruction_view:
    value = literal(view)
    if view.operation == "sandbox__unmount" and value[0] is not None:
      path = value[0]
      if os.path.dirname(path) != dirpa__sandbox or RE__MOUNT_POINT.fullmatch(os.path.basename(path)) is None:
        list__problem.append(f"@{view.index} sandbox__unmount: {clean(path)} is not mount_<k> in the sandbox {clean(dirpa__sandbox)}")
    if view.operation in ("account__make_joining" ,"account__stand_in") and value[0] is not None:
      if not is__temporary_name(value[0] ,uid):
        list__problem.append(f"@{view.index} {view.operation}: {clean(value[0])} is not a temporary account of {clean(gate_invoking_account)}")
  return list__problem

def check_validity(list__instruction_view ,data ,constraint ,gate_invoking_account):
  uid = uid__invoking()
  dirpa__sandbox = constraint.dirp__sandbox(gate_invoking_account)
  uid_range = constraint.uid_range__temporary()
  list__mount = list__mount_of(uid ,dirpa__sandbox)
  set__account = {e.pw_name for e in list__temporary(uid ,uid_range) if not is__stale(e)}
  list__problem = []
  count_of__make ,count_of__mount = 0 ,0
  for view in list__instruction_view:
    value = literal(view)
    if view.operation == "sandbox__unmount" and value[0] is not None and value[0] not in list__mount:
      list__problem.append(f"@{view.index} sandbox__unmount: {clean(value[0])} has no mount this gate made for {clean(gate_invoking_account)}")
    if view.operation in ("account__make_joining" ,"account__stand_in") and value[0] is not None and value[0] not in set__account:
      list__problem.append(f"@{view.index} {view.operation}: there is no temporary account {clean(value[0])}")
    if view.operation in ("account__make" ,"account__make_joining"):
      count_of__make += 1
    if view.operation == "sandbox__mount":
      count_of__mount += 1
  if count_of__make and len(set__account) + count_of__make > constraint.count_max__account():
    list__problem.append(f"{len(set__account)} temporary accounts, and {count_of__make} more would pass count_max__account, {constraint.count_max__account()}; sandbox__clear deletes them")
  if count_of__mount and len(list__mount) + count_of__mount > constraint.count_max__mount():
    list__problem.append(f"{len(list__mount)} mounts, and {count_of__mount} more would pass count_max__mount, {constraint.count_max__mount()}; sandbox__clear ends them")
  return list__problem

def check_filesystem(list__instruction_view ,data ,constraint ,gate_invoking_account):
  list__problem = []
  problem = sandbox__problem(constraint.dirp__sandbox(gate_invoking_account) ,uid__invoking())
  if problem:
    list__problem.append(f"sandbox: {problem}")
  if any(view.operation == "sandbox__mount" for view in list__instruction_view) and not os.path.exists("/dev/fuse"):
    list__problem.append("there is no /dev/fuse")
  return list__problem

LIST__CHECK = (
  ("language" ,check_language)
  ,("constraint" ,check_constraint)
  ,("validity" ,check_validity)
  ,("filesystem" ,check_filesystem)
)
