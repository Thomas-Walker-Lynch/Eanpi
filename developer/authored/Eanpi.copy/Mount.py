# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount

Making and ending a mount. A mount presents one store at one mount point,
through one FUSE connection. It is given its store, its mount point, its
owner, its id maps for uids and for gids, and its work directory.

Making a mount opens the store's root as an O_PATH descriptor and keeps it;
checks that the work directory is root's, with mode 0700, and on the same
file system as the store, by device number and by mount, so that a rename
between them works; makes the work directory's stage/ and journal/; checks
that the mount point is a directory with no mount on it; opens /dev/fuse;
and calls mount. The kernel's INIT is answered by the server, as any
request is. "Root's" is checked as the server's own uid, which in use is
root's, so that the tests that mount nothing run under any account.

A Mount can also be made without FUSE, given a channel: an object with a
write method that is given each reply. The tests use one, ChannelRecord.
"""

import os ,stat ,errno

import Kernel
import IdMap
import Node
import Handle

FILESYSTEM_TYPE = "fuse.Eanpi"
SOURCE = "Eanpi"
DIRN_STAGE = b"stage"
DIRN_JOURNAL = b"journal"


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


class Mount:

  def __init__(self ,store ,target ,owner ,uid_map ,gid_map ,work):
    self.store = os.path.abspath(os.fsencode(store))
    self.target = os.path.abspath(os.fsencode(target))
    self.work = os.path.abspath(os.fsencode(work))
    self.owner = (int(owner[0]) ,int(owner[1]))
    self.uid_map = id_map__of(uid_map)
    self.gid_map = id_map__of(gid_map)
    self.fd_fuse = None
    self.channel = None
    self.minor = None
    self.fd_root = os.open(self.store ,os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    self.fd_work = None
    try:
      root = Kernel.statx(self.fd_root)
      self.dev_store = root.dev()
      self.mnt_id_store = root.mnt_id
      self.fd_work = os.open(self.work ,os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
      self.work__check()
      self.fd_stage = self.work__directory(DIRN_STAGE)
      self.fd_journal = self.work__directory(DIRN_JOURNAL)
    except BaseException:
      os.close(self.fd_root)
      if self.fd_work is not None: os.close(self.fd_work)
      raise
    self.node_table = Node.NodeTable(self.fd_root)
    self.handle_table = Handle.HandleTable()

  def work__check(self):
    work = Kernel.statx(self.fd_work)
    if work.uid != os.geteuid() or stat.S_IMODE(work.mode) != 0o700:
      raise OSError(errno.EPERM ,f"work directory {os.fsdecode(self.work)} is to be root's with mode 0700")
    if work.dev() != self.dev_store or work.mnt_id != self.mnt_id_store:
      raise OSError(errno.EXDEV ,f"work directory {os.fsdecode(self.work)} is not on the store's file system and mount")

  def work__directory(self ,name):
    try:
      os.mkdir(name ,0o700 ,dir_fd=self.fd_work)
    except FileExistsError:
      pass
    fd = os.open(name ,os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=self.fd_work)
    st = os.stat(fd)
    if st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700:
      os.close(fd)
      raise OSError(errno.EPERM ,f"{os.fsdecode(self.work)}/{os.fsdecode(name)} is to be root's with mode 0700")
    return fd

  def description(self):
    """The mount as the control socket's status gives it."""
    return {
      "store": os.fsdecode(self.store)
      ,"target": os.fsdecode(self.target)
      ,"owner": list(self.owner)
      ,"uid_map": self.uid_map.list__line()
      ,"gid_map": self.gid_map.list__line()
      ,"work": os.fsdecode(self.work)
    }

  def close(self):
    """Closes every descriptor the mount holds, the FUSE descriptor included."""
    self.handle_table.close_all()
    self.node_table.close_all()
    for fd in (self.fd_stage ,self.fd_journal ,self.fd_work ,self.fd_root ,self.fd_fuse):
      if fd is None: continue
      try:
        os.close(fd)
      except OSError:
        pass
    self.fd_fuse = None


def fuse__mount(mount):
  """Mounts the store at the mount's mount point through a new FUSE
  connection, and gives the mount its channel."""
  st = os.stat(mount.target)
  if not stat.S_ISDIR(st.st_mode):
    raise OSError(errno.ENOTDIR ,f"mount point {os.fsdecode(mount.target)} is not a directory")
  if is__mount_point(mount.target):
    raise OSError(errno.EBUSY ,f"mount point {os.fsdecode(mount.target)} already has a mount (a dead Eanpi mount is ended with umount -l)")
  fd = os.open("/dev/fuse" ,os.O_RDWR | os.O_CLOEXEC)
  try:
    data = f"fd={fd},rootmode=40000,user_id=0,group_id=0,allow_other,default_permissions"
    Kernel.mount(SOURCE ,mount.target ,FILESYSTEM_TYPE ,Kernel.MS_NOSUID | Kernel.MS_NODEV ,data)
  except BaseException:
    os.close(fd)
    raise
  mount.fd_fuse = fd
  mount.channel = Channel(fd)

def make(store ,target ,owner ,uid_map ,gid_map ,work ,channel=None):
  """Makes a mount. Given a channel, the mount is made without FUSE, and its
  replies go to the channel."""
  mount = Mount(store ,target ,owner ,uid_map ,gid_map ,work)
  try:
    if channel is not None: mount.channel = channel
    else: fuse__mount(mount)
  except BaseException:
    mount.close()
    raise
  return mount

def end(mount ,flags=0):
  """Unmounts a mount made with FUSE. The descriptors are closed when the
  server sees the connection end."""
  if mount.fd_fuse is not None:
    Kernel.umount2(mount.target ,flags)
