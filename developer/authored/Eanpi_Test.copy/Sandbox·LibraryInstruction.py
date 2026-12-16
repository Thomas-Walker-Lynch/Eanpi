# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox·LibraryInstruction - the implementation of the Sandbox instructions.

The interpreter makes one LibraryInstruction for each journal and calls its
functions, one for each operation specifier of the definition,
Sandbox·Language.py, given each instruction's arguments by position. It
runs with root's rights, and checks again, as it acts, what the guard
checked, as the system can change between the two:

  1. The sandbox is opened once, a directory at a time from /, none through
     a symbolic link, each checked owned by root or the gate invoking
     account and writable by no other account; work is done from that
     descriptor, so it lands in the directory checked.
  2. A mount point is made with mkdir in the sandbox's descriptor and
     opened with O_PATH | O_NOFOLLOW, and the mount is placed on that
     descriptor through the new mount interface, fsopen, fsconfig, fsmount
     and move_mount, so it lands on the directory checked and nowhere else.
  3. A mount is ended only when /proc/self/mountinfo shows it is one this
     gate made for the account; through the sandbox's descriptor, with
     UMOUNT_NOFOLLOW, lazily, as Eanpi ends its own.
  4. A uid chosen for a temporary account is checked unused by every
     account and group, the name by both, and the counts again.

Before its first instruction it deletes the gate invoking account's
temporary accounts that are more than a day old, after killing their
processes, so a temporary account cannot outlive the next use of the gate
by more than a day, whatever happened to the test that made it.

Accounts are made and deleted with groupadd, useradd, userdel and groupdel,
run with fixed argument lists, so the account files' locking and the shadow
file are theirs to handle. A temporary account has its own group, of the
same number, no home, the shell nologin, a locked password, and an expiry
date the day after it was made.
"""

import os ,pwd ,grp ,re ,signal ,socket ,stat ,subprocess ,time ,datetime ,ctypes ,ctypes.util ,errno
from pathlib import Path

import Sandbox·GuardCheck as Check

PYTHON = "/usr/bin/python3"
FILEPA__STAND_IN = str(Path(__file__).resolve().parent / "Sandbox·StandIn.py")
LIST__NOLOGIN = ("/usr/bin/nologin" ,"/usr/sbin/nologin" ,"/sbin/nologin")
PATH_TOOL = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin" ,"LANG": "C.UTF-8"}


# --------------------------------------------------------------------------------
# the system calls of the new mount interface, through ctypes; the numbers are
# common to every architecture

libc = ctypes.CDLL(ctypes.util.find_library("c") or None ,use_errno=True)
libc.syscall.restype = ctypes.c_long

SYS_move_mount ,SYS_fsopen ,SYS_fsconfig ,SYS_fsmount = 429 ,430 ,431 ,432
FSOPEN_CLOEXEC = 1
FSCONFIG_SET_FLAG ,FSCONFIG_SET_STRING ,FSCONFIG_CMD_CREATE = 0 ,1 ,6
FSMOUNT_CLOEXEC = 1
MOUNT_ATTR_NOSUID ,MOUNT_ATTR_NODEV = 0x2 ,0x4
MOVE_MOUNT_F_EMPTY_PATH ,MOVE_MOUNT_T_EMPTY_PATH = 0x4 ,0x40
MNT_DETACH ,UMOUNT_NOFOLLOW = 2 ,8

def error__raise(name ,fd_context=None):
  number = ctypes.get_errno()
  message = os.strerror(number)
  if fd_context is not None:
    # fsconfig leaves its reasons on the context's descriptor, one line each
    try:
      while True:
        line = os.read(fd_context ,512)
        if not line: break
        message += f"; {line.decode(errors='replace').strip()}"
    except OSError:
      pass
  raise OSError(number ,f"{name}: {message}")

def fsopen(name):
  fd = libc.syscall(ctypes.c_long(SYS_fsopen) ,ctypes.c_char_p(name.encode()) ,ctypes.c_uint(FSOPEN_CLOEXEC))
  if fd < 0: error__raise("fsopen")
  return fd

def fsconfig(fd ,command ,key=None ,value=None):
  result = libc.syscall(
    ctypes.c_long(SYS_fsconfig) ,ctypes.c_int(fd) ,ctypes.c_uint(command)
    ,ctypes.c_char_p(key.encode() if key is not None else None)
    ,ctypes.c_char_p(value.encode() if value is not None else None) ,ctypes.c_int(0)
  )
  if result < 0: error__raise(f"fsconfig {key or 'create'}" ,fd)

def fsmount(fd ,attr):
  fd_mount = libc.syscall(ctypes.c_long(SYS_fsmount) ,ctypes.c_int(fd) ,ctypes.c_uint(FSMOUNT_CLOEXEC) ,ctypes.c_uint(attr))
  if fd_mount < 0: error__raise("fsmount" ,fd)
  return fd_mount

def move_mount(fd_from ,fd_to):
  result = libc.syscall(
    ctypes.c_long(SYS_move_mount) ,ctypes.c_int(fd_from) ,ctypes.c_char_p(b"")
    ,ctypes.c_int(fd_to) ,ctypes.c_char_p(b"") ,ctypes.c_uint(MOVE_MOUNT_F_EMPTY_PATH | MOVE_MOUNT_T_EMPTY_PATH)
  )
  if result < 0: error__raise("move_mount")

libc.umount2.argtypes = (ctypes.c_char_p ,ctypes.c_int)
def umount2(path ,flags):
  if libc.umount2(os.fsencode(path) ,flags) != 0: error__raise("umount2")


# --------------------------------------------------------------------------------
# accounts

def tool__run(argv):
  "runs an account tool with a fixed argument list; raises OSError with its message when it fails"
  result = subprocess.run(argv ,env=PATH_TOOL ,stdin=subprocess.DEVNULL ,capture_output=True ,text=True)
  if result.returncode != 0:
    raise OSError(errno.EPERM ,f"{' '.join(argv)}: {(result.stderr or result.stdout).strip() or f'exit status {result.returncode}'}")

def list__pid_of(set__uid):
  "the processes whose real, effective or saved uid is in the set"
  result = []
  for name in os.listdir("/proc"):
    if not name.isdigit(): continue
    try:
      with open(f"/proc/{name}/status") as f:
        for line in f:
          if line.startswith("Uid:"):
            if set(int(n) for n in line.split()[1:4]) & set__uid:
              result.append(int(name))
            break
    except OSError:
      pass
  return result

def process__kill(set__uid ,timeout=10):
  "kills every process of these uids, until none is left or timeout seconds pass; returns how many were killed"
  killed = set()
  end = time.monotonic() + timeout
  while True:
    list__pid = list__pid_of(set__uid)
    if not list__pid: return len(killed)
    if time.monotonic() > end:
      raise OSError(errno.EBUSY ,f"processes {list__pid} of the temporary accounts did not end")
    for pid in list__pid:
      try:
        os.kill(pid ,signal.SIGKILL)
        killed.add(pid)
      except ProcessLookupError:
        pass
    time.sleep(0.05)

def account__delete(entry):
  "deletes a temporary account and its group"
  tool__run(["userdel" ,entry.pw_name])
  try:
    grp.getgrnam(entry.pw_name)
  except KeyError:
    return
  tool__run(["groupdel" ,entry.pw_name])


# --------------------------------------------------------------------------------
# the interpreter's side

class LibraryInstruction:
  """
  The instructions of one journal, for the gate invoking account. Given the
  guard program, whose constraints give the sandbox, the range of uids and
  the counts.
  """

  def __init__(self ,constraint ,gate_invoking_account ,log):
    self._log = log
    self._constraint = constraint
    self._user_name = gate_invoking_account
    self._uid = Check.uid__invoking()
    self._gid = Check.gid__invoking()
    self._dirpa__sandbox = constraint.dirp__sandbox(gate_invoking_account)
    self._uid_range = constraint.uid_range__temporary()
    self._fd__sandbox = None
    self._is__prepared = False

  # ----------------------------------------
  # shared steps

  def _sandbox(self):
    if self._fd__sandbox is None:
      try:
        self._fd__sandbox = Check.sandbox__open(self._dirpa__sandbox ,self._uid)
      except Check.SandboxError as error:
        raise OSError(errno.EPERM ,f"sandbox: {error}")
    return self._fd__sandbox

  def _prepare(self):
    """Once a journal: the account is allowed, the uid range is sound, and
    temporary accounts more than a day old are deleted."""
    if self._is__prepared: return
    if self._constraint.is__allowed_account(self._user_name) is not True:
      raise OSError(errno.EPERM ,f"{self._user_name} is not allowed to use this gate")
    if not Check.is__uid_range(self._uid_range):
      raise OSError(errno.EINVAL ,"the constraints' uid_range__temporary is not a range of numbers from 1000 up, short of 65534")
    list__stale = [e for e in Check.list__temporary(self._uid ,self._uid_range) if Check.is__stale(e)]
    if list__stale:
      process__kill({e.pw_uid for e in list__stale})
      for entry in list__stale:
        account__delete(entry)
        self._log("deleted" ,f"temporary account {entry.pw_name}, more than a day old")
    self._is__prepared = True

  def _temporary(self ,name):
    "the entry of a temporary account of this account, not stale; raises OSError"
    for entry in Check.list__temporary(self._uid ,self._uid_range):
      if entry.pw_name == name and not Check.is__stale(entry):
        return entry
    raise OSError(errno.ENOENT ,f"there is no temporary account {name} of {self._user_name}")

  def _mount_point(self ,path):
    "the name of a mount point this gate made for the account, given its path; raises OSError"
    if os.path.dirname(path) != self._dirpa__sandbox or Check.RE__MOUNT_POINT.fullmatch(os.path.basename(path)) is None:
      raise OSError(errno.EINVAL ,f"{path} is not mount_<k> in the sandbox")
    if path not in Check.list__mount_of(self._uid ,self._dirpa__sandbox):
      raise OSError(errno.ENOENT ,f"{path} has no mount this gate made for {self._user_name}")
    return os.path.basename(path)

  def _unmount(self ,name):
    "ends the mount at mount point name in the sandbox lazily, and removes the mount point"
    fd = self._sandbox()
    umount2(f"/proc/self/fd/{fd}/{name}" ,MNT_DETACH | UMOUNT_NOFOLLOW)
    try:
      os.rmdir(name ,dir_fd=fd)
    except OSError as error:
      self._log("kept" ,f"{self._dirpa__sandbox}/{name}: {error.strerror}")
    self._log("unmounted" ,f"{self._dirpa__sandbox}/{name}")

  def _account__make(self ,join ,account):
    self._prepare()
    list__temporary = [e for e in Check.list__temporary(self._uid ,self._uid_range) if not Check.is__stale(e)]
    if len(list__temporary) >= self._constraint.count_max__account():
      raise OSError(errno.EUSERS ,f"{len(list__temporary)} temporary accounts already; count_max__account is {self._constraint.count_max__account()}")
    group__join = None
    if join is not None:
      group__join = grp.getgrgid(self._temporary(join).pw_gid).gr_name
    k = 1
    while not Check.is__name_free(f"{Check.name__prefix(self._uid)}{k}"):
      k += 1
    name = f"{Check.name__prefix(self._uid)}{k}"
    number = next((n for n in self._uid_range if Check.is__uid_free(n)) ,None)
    if number is None:
      raise OSError(errno.EUSERS ,f"no uid is free in {self._uid_range.start} to {self._uid_range.stop - 1}")
    shell = next((p for p in LIST__NOLOGIN if os.path.exists(p)) ,LIST__NOLOGIN[0])
    expire = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
    tool__run(["groupadd" ,"-g" ,str(number) ,name])
    try:
      argv = ["useradd" ,"-u" ,str(number) ,"-g" ,str(number) ,"-M" ,"-d" ,"/nonexistent" ,"-s" ,shell
              ,"-e" ,expire ,"-c" ,Check.comment__now()]
      if group__join is not None:
        argv += ["-G" ,group__join]
      tool__run(argv + [name])
    except BaseException:
      tool__run(["groupdel" ,name])
      raise
    entry = pwd.getpwnam(name)
    if (entry.pw_uid ,entry.pw_gid) != (number ,number):
      raise OSError(errno.EIO ,f"{name} was made with uid {entry.pw_uid} and gid {entry.pw_gid}, not {number}")
    self._log("made" ,f"temporary account {name}, uid {number}" + (f", in group {group__join}" if group__join else ""))
    account.append({"name": name ,"uid": number ,"gid": number})

  # ----------------------------------------
  # the instructions

  def sandbox__mount(self ,mount):
    self._prepare()
    if len(Check.list__mount_of(self._uid ,self._dirpa__sandbox)) >= self._constraint.count_max__mount():
      raise OSError(errno.EUSERS ,f"count_max__mount is {self._constraint.count_max__mount()}, and that many mounts are made")
    fd_sandbox = self._sandbox()
    set__name = set(os.listdir(fd_sandbox))
    k = 1
    while f"mount_{k}" in set__name:
      k += 1
    name = f"mount_{k}"
    path = f"{self._dirpa__sandbox}/{name}"
    os.mkdir(name ,0o755 ,dir_fd=fd_sandbox)
    fd_point ,fd_fuse ,fd_context ,fd_mount = None ,None ,None ,None
    is__mounted = False
    try:
      os.chown(name ,self._uid ,self._gid ,dir_fd=fd_sandbox ,follow_symlinks=False)
      fd_point = os.open(name ,os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=fd_sandbox)
      st = os.fstat(fd_point)
      if not stat.S_ISDIR(st.st_mode) or st.st_uid != self._uid:
        raise OSError(errno.EPERM ,f"{path} changed after it was made")
      fd_fuse = os.open("/dev/fuse" ,os.O_RDWR | os.O_CLOEXEC)
      fd_context = fsopen("fuse")
      fsconfig(fd_context ,FSCONFIG_SET_STRING ,"source" ,Check.SOURCE)
      fsconfig(fd_context ,FSCONFIG_SET_STRING ,"subtype" ,Check.FILESYSTEM_TYPE.split(".")[1])
      fsconfig(fd_context ,FSCONFIG_SET_STRING ,"fd" ,str(fd_fuse))
      fsconfig(fd_context ,FSCONFIG_SET_STRING ,"rootmode" ,"40000")
      fsconfig(fd_context ,FSCONFIG_SET_STRING ,"user_id" ,str(self._uid))
      fsconfig(fd_context ,FSCONFIG_SET_STRING ,"group_id" ,str(self._gid))
      fsconfig(fd_context ,FSCONFIG_SET_FLAG ,"allow_other")
      fsconfig(fd_context ,FSCONFIG_SET_FLAG ,"default_permissions")
      fsconfig(fd_context ,FSCONFIG_CMD_CREATE)
      fd_mount = fsmount(fd_context ,MOUNT_ATTR_NOSUID | MOUNT_ATTR_NODEV)
      move_mount(fd_mount ,fd_point)
      is__mounted = True
    except BaseException:
      if fd_fuse is not None: os.close(fd_fuse)
      try:
        os.rmdir(name ,dir_fd=fd_sandbox)
      except OSError:
        pass
      raise
    finally:
      for fd in (fd_point ,fd_context ,fd_mount):
        if fd is not None: os.close(fd)
    # The kernel's INIT waits on /dev/fuse for the server the test runs; the
    # mount point is not touched here, as a lookup on it would wait for it too.
    self._log("mounted" ,f"{path}, for {self._user_name}")
    mount.append({"path": path ,"fuse": fd_fuse})

  def sandbox__unmount(self ,path):
    self._prepare()
    self._unmount(self._mount_point(path))

  def account__make(self ,account):
    self._account__make(None ,account)

  def account__make_joining(self ,account_name ,account):
    self._account__make(account_name ,account)

  def account__stand_in(self ,account_name ,stand_in):
    """Starts Sandbox·StandIn.py under the temporary account, given the
    sandbox's descriptor and one end of a socket pair, in a session of its
    own, with no other descriptor open; the other end is the result."""
    self._prepare()
    entry = self._temporary(account_name)
    fd_sandbox = self._sandbox()
    list__group = os.getgrouplist(entry.pw_name ,entry.pw_gid)
    socket__here ,socket__there = socket.socketpair(socket.AF_UNIX ,socket.SOCK_STREAM)
    fd_there = socket__there.fileno()
    def drop():
      os.setgroups(list__group)
      os.setgid(entry.pw_gid)
      os.setuid(entry.pw_uid)
      os.umask(0o022)
    try:
      subprocess.Popen(
        [PYTHON ,"-I" ,"-B" ,FILEPA__STAND_IN ,str(fd_sandbox) ,str(fd_there)]
        ,pass_fds=(fd_sandbox ,fd_there) ,stdin=subprocess.DEVNULL ,stdout=subprocess.DEVNULL ,stderr=subprocess.DEVNULL
        ,start_new_session=True ,preexec_fn=drop ,env={"PATH": "/usr/bin:/bin" ,"LANG": "C.UTF-8"} ,cwd="/"
      )
    except BaseException:
      socket__here.close()
      raise
    finally:
      socket__there.close()
    self._log("started" ,f"a stand-in under {entry.pw_name}")
    stand_in.append(socket__here.detach())

  def sandbox__clear(self ,clear):
    """Kills the processes of this account's temporary accounts, ends its
    mounts, deletes the accounts and removes the empty mount points."""
    self._prepare()
    list__entry = Check.list__temporary(self._uid ,self._uid_range)
    count_of__process = process__kill({e.pw_uid for e in list__entry}) if list__entry else 0
    list__point = Check.list__mount_of(self._uid ,self._dirpa__sandbox)
    for path in list__point:
      self._unmount(os.path.basename(path))
    for entry in list__entry:
      account__delete(entry)
      self._log("deleted" ,f"temporary account {entry.pw_name}")
    fd_sandbox = self._sandbox()
    for name in os.listdir(fd_sandbox):
      if Check.RE__MOUNT_POINT.fullmatch(name):
        try:
          os.rmdir(name ,dir_fd=fd_sandbox)
        except OSError:
          pass
    clear.append({"count_of__process": count_of__process ,"count_of__mount": len(list__point) ,"count_of__account": len(list__entry)})

  def release(self):
    if self._fd__sandbox is not None:
      os.close(self._fd__sandbox)
      self._fd__sandbox = None
