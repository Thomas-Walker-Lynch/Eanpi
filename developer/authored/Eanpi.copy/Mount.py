# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount

Making and ending a mount. A mount presents one store at one mount point,
through one FUSE connection. It is given its store, its mount point, its
owner, its id maps for uids and for gids, the root of the storage the store
is on, and the continuity Account-Tree's attach found for that storage.

Making a mount opens the store's root as an O_PATH descriptor and keeps it;
finds the storage's transfer directory, home/Account-Tree/transfer under the
storage's root, making it when absent; checks that it is root's, with mode
0700, and on the same file system as the store, by device number and by
mount, so that a rename between it and the store works; makes its stage/;
checks that the mount point is a directory with no mount on it; opens
/dev/fuse; and calls mount. The storage's record, record.sqlite3 in the
transfer directory, is opened by those that use it (Transfer·Record). The kernel's INIT is answered by the server, as any
request is. "Root's" is checked as the server's own uid, which in use is
root's, so that the tests that mount nothing run under any account.

A Mount can also be made without FUSE, given a channel: an object with a
write method that is given each reply. The tests use one, ChannelRecord.

The kernel's side of a mount, making it and ending it, is done by a fuse
object, a test argument: FUSE, the one in use, mounts and unmounts with the
system calls. A test gives one whose mount hands over the /dev/fuse
descriptor of a mount the Eanpi_Test gate made, and whose unmount asks the
gate to end it, so the server serves the mount as it would one of its own.
"""

import os ,stat ,errno

import Kernel
import IdMap
import Node
import Handle

FILESYSTEM_TYPE = "fuse.Eanpi"
SOURCE = "Eanpi"
PATH_TRANSFER = b"home/Account-Tree/transfer"
DIRN_STAGE = b"stage"
FILEN_RECORD = b"record.sqlite3"
CONTINUITY = ("new" ,"forward" ,"backwards" ,"sideways" ,"unrelated")


class Channel:
  """Writes replies to a mount's /dev/fuse descriptor."""
  def __init__(self ,fd):
    self.fd = fd
  def write(self ,data):
    os.write(self.fd ,data)

class ChannelRecord:
  """A stand-in for the FUSE descriptor, that records each reply written to it."""
  def __init__(self):
    self.list_reply = []
  def write(self ,data):
    self.list_reply.append(bytes(data))
  def take(self):
    """The replies recorded since the last take."""
    result = self.list_reply
    self.list_reply = []
    return result


def id_map__of(value):
  return value if isinstance(value ,IdMap.IdMap) else IdMap.IdMap(value)

def mountinfo__list_point():
  """The mount points of this process's mount namespace, as bytes."""
  result = []
  with open("/proc/self/mountinfo" ,"rb") as f:
    for line in f:
      field = line.split(b" ")
      if len(field) > 4: result.append(mountinfo__unescape(field[4]))
  return result

def mountinfo__unescape(text):
  out = bytearray()
  i = 0
  while i < len(text):
    if text[i:i + 1] == b"\\" and i + 4 <= len(text) and text[i + 1:i + 4].isdigit():
      out.append(int(text[i + 1:i + 4] ,8))
      i += 4
    else:
      out += text[i:i + 1]
      i += 1
  return bytes(out)

def is__mount_point(path):
  return os.path.realpath(path) in mountinfo__list_point()

def mountinfo__type(path):
  """The file system type of the topmost mount at path, as text, or None.
  In a mountinfo line the type follows the field '-'."""
  point = os.path.realpath(path)
  found = None
  with open("/proc/self/mountinfo" ,"rb") as f:
    for line in f:
      field = line.rstrip(b"\n").split(b" ")
      if len(field) > 4 and mountinfo__unescape(field[4]) == point and b"-" in field:
        found = field[field.index(b"-") + 1].decode("utf-8" ,"replace")
  return found

def dead__end(target):
  """Ends a dead Eanpi mount at target, lazily: one a server left when it
  died, which answers ENOTCONN to everything, the stat of its root included.
  The caller has made sure this server does not serve target. Returns
  whether there was one."""
  if mountinfo__type(target) != FILESYSTEM_TYPE: return False
  Kernel.umount2(target ,Kernel.MNT_DETACH)
  return True


class Mount:

  def __init__(self ,store ,target ,owner ,uid_map ,gid_map ,storage ,continuity="new"):
    if continuity not in CONTINUITY: raise ValueError(f"continuity is one of {', '.join(CONTINUITY)}: {continuity!r}")
    self.store = os.path.abspath(os.fsencode(store))
    self.target = os.path.abspath(os.fsencode(target))
    self.storage = os.path.abspath(os.fsencode(storage))
    self.continuity = continuity
    self.transfer = os.path.join(self.storage ,PATH_TRANSFER)
    self.filep_record = os.fsdecode(os.path.join(self.transfer ,FILEN_RECORD))
    self.owner = (int(owner[0]) ,int(owner[1]))
    self.uid_map = id_map__of(uid_map)
    self.gid_map = id_map__of(gid_map)
    self.fd_fuse = None
    self.fuse = None
    self.channel = None
    self.minor = None
    self.fd_root = os.open(self.store ,os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    self.fd_transfer = None
    self.fd_stage = None
    try:
      root = Kernel.statx(self.fd_root)
      self.dev_store = root.dev()
      self.mnt_id_store = root.mnt_id
      self.fd_transfer = self.transfer__open()
      self.fd_stage = self.transfer__directory(DIRN_STAGE)
    except BaseException:
      for fd in (self.fd_root ,self.fd_transfer):
        if fd is not None: os.close(fd)
      raise
    self.node_table = Node.NodeTable(self.fd_root)
    self.handle_table = Handle.HandleTable()

  def transfer__open(self):
    """Opens the storage's transfer directory, making it when absent, and
    checks it: root's, mode 0700, on the store's file system and mount."""
    parent = os.path.dirname(self.transfer)
    try:
      os.mkdir(self.transfer ,0o700)
    except FileExistsError:
      pass
    except FileNotFoundError:
      raise OSError(errno.ENOENT ,f"the storage {os.fsdecode(self.storage)} has no Account-Tree directory, {os.fsdecode(parent)}")
    fd = os.open(self.transfer ,os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
      sx = Kernel.statx(fd)
      if sx.uid != os.geteuid() or stat.S_IMODE(sx.mode) != 0o700:
        raise OSError(errno.EPERM ,f"transfer directory {os.fsdecode(self.transfer)} is to be root's with mode 0700")
      if sx.dev() != self.dev_store or sx.mnt_id != self.mnt_id_store:
        raise OSError(errno.EXDEV ,f"transfer directory {os.fsdecode(self.transfer)} is not on the store's file system and mount")
    except BaseException:
      os.close(fd)
      raise
    return fd

  def transfer__directory(self ,name):
    try:
      os.mkdir(name ,0o700 ,dir_fd=self.fd_transfer)
    except FileExistsError:
      pass
    fd = os.open(name ,os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=self.fd_transfer)
    st = os.stat(fd)
    if st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700:
      os.close(fd)
      raise OSError(errno.EPERM ,f"{os.fsdecode(self.transfer)}/{os.fsdecode(name)} is to be root's with mode 0700")
    return fd

  def description(self):
    """The mount as the control socket's status gives it."""
    return {
      "store": os.fsdecode(self.store)
      ,"target": os.fsdecode(self.target)
      ,"owner": list(self.owner)
      ,"uid_map": self.uid_map.list__line()
      ,"gid_map": self.gid_map.list__line()
      ,"storage": os.fsdecode(self.storage)
      ,"continuity": self.continuity
    }

  def close(self):
    """Closes every descriptor the mount holds, the FUSE descriptor included."""
    self.handle_table.close_all()
    self.node_table.close_all()
    for fd in (self.fd_stage ,self.fd_transfer ,self.fd_root ,self.fd_fuse):
      if fd is None: continue
      try:
        os.close(fd)
      except OSError:
        pass
    self.fd_fuse = None


def fuse__mount(mount):
  """Mounts the store at the mount's mount point through a new FUSE
  connection. Returns its /dev/fuse descriptor. A dead Eanpi mount at the
  mount point, left by a server that died, is ended first."""
  dead__end(mount.target)
  st = os.stat(mount.target)
  if not stat.S_ISDIR(st.st_mode):
    raise OSError(errno.ENOTDIR ,f"mount point {os.fsdecode(mount.target)} is not a directory")
  if is__mount_point(mount.target):
    raise OSError(errno.EBUSY ,f"mount point {os.fsdecode(mount.target)} already has a mount, and not a dead Eanpi mount")
  fd = os.open("/dev/fuse" ,os.O_RDWR | os.O_CLOEXEC)
  try:
    data = f"fd={fd},rootmode=40000,user_id=0,group_id=0,allow_other,default_permissions"
    Kernel.mount(SOURCE ,mount.target ,FILESYSTEM_TYPE ,Kernel.MS_NOSUID | Kernel.MS_NODEV ,data)
  except BaseException:
    os.close(fd)
    raise
  return fd

class Fuse:
  """The kernel's side of a mount: mount(mount) makes the FUSE mount at the
  mount's mount point and returns its /dev/fuse descriptor; unmount(target ,
  flags) ends the mount at a mount point."""
  def mount(self ,mount):
    return fuse__mount(mount)
  def unmount(self ,target ,flags=0):
    Kernel.umount2(target ,flags)

FUSE = Fuse()

def fuse__attach(mount ,fuse=FUSE):
  """Makes the kernel's side of the mount through fuse, and gives the mount
  its channel."""
  fd = fuse.mount(mount)
  mount.fd_fuse = fd
  mount.fuse = fuse
  mount.channel = Channel(fd)

def make(store ,target ,owner ,uid_map ,gid_map ,storage ,channel=None ,continuity="new" ,fuse=FUSE):
  """Makes a mount. Given a channel, the mount is made without FUSE, and its
  replies go to the channel. fuse, a test argument, makes and ends the
  kernel's side."""
  mount = Mount(store ,target ,owner ,uid_map ,gid_map ,storage ,continuity)
  try:
    if channel is not None: mount.channel = channel
    else: fuse__attach(mount ,fuse)
  except BaseException:
    mount.close()
    raise
  return mount

def end(mount ,flags=0):
  """Unmounts a mount made with FUSE. The descriptors are closed when the
  server sees the connection end."""
  if mount.fd_fuse is not None:
    mount.fuse.unmount(mount.target ,flags)
