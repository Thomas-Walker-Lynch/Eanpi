# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Kernel

The kernel calls Eanpi makes that Python's standard library lacks, made
through ctypes: mount, umount2, openat2, renameat2, statx, fchownat and
utimensat on a descriptor alone (AT_EMPTY_PATH), fallocate with a mode,
and the FICLONE ioctl. Each raises OSError, with the errno the kernel gave,
when the call fails.
"""

import os ,ctypes ,ctypes.util ,struct ,fcntl ,errno

libc = ctypes.CDLL(ctypes.util.find_library("c") or None ,use_errno=True)

# ----------------------------------------
# constants, as the kernel's headers spell them

MS_NOSUID = 0x2
MS_NODEV = 0x4
MNT_DETACH = 0x2

RENAME_NOREPLACE = 1 << 0
RENAME_EXCHANGE = 1 << 1
RENAME_WHITEOUT = 1 << 2

RESOLVE_NO_XDEV = 0x01
RESOLVE_NO_MAGICLINKS = 0x02
RESOLVE_NO_SYMLINKS = 0x04
RESOLVE_BENEATH = 0x08

AT_FDCWD = -100
AT_SYMLINK_NOFOLLOW = 0x100
AT_EMPTY_PATH = 0x1000

STATX_BASIC_STATS = 0x07ff
STATX_MNT_ID = 0x1000
STATX_ATTR_IMMUTABLE = 0x10
STATX_ATTR_APPEND = 0x20

UTIME_NOW = (1 << 30) - 1
UTIME_OMIT = (1 << 30) - 2

FICLONE = 0x40049409

SYS_openat2 = 437   # one number on every architecture, as for all calls from 403 on


def error_raise(name):
  number = ctypes.get_errno()
  raise OSError(number ,f"{name}: {os.strerror(number)}")

def path_bytes(path):
  return os.fsencode(path) if path is not None else None


# ----------------------------------------
# mounting

libc.mount.argtypes = (ctypes.c_char_p ,ctypes.c_char_p ,ctypes.c_char_p ,ctypes.c_ulong ,ctypes.c_char_p)
libc.umount2.argtypes = (ctypes.c_char_p ,ctypes.c_int)

def mount(source ,target ,fstype ,flags ,data):
  if libc.mount(path_bytes(source) ,path_bytes(target) ,path_bytes(fstype) ,flags ,path_bytes(data)) != 0:
    error_raise("mount")

def umount2(target ,flags=0):
  if libc.umount2(path_bytes(target) ,flags) != 0:
    error_raise("umount2")


# ----------------------------------------
# opening and renaming

class OpenHow(ctypes.Structure):
  _fields_ = [("flags" ,ctypes.c_uint64) ,("mode" ,ctypes.c_uint64) ,("resolve" ,ctypes.c_uint64)]

libc.syscall.restype = ctypes.c_long

def openat2(dirfd ,path ,flags ,mode=0 ,resolve=0):
  how = OpenHow(flags | os.O_CLOEXEC ,mode ,resolve)
  fd = libc.syscall(
    ctypes.c_long(SYS_openat2) ,ctypes.c_int(dirfd) ,ctypes.c_char_p(path_bytes(path))
    ,ctypes.byref(how) ,ctypes.c_size_t(ctypes.sizeof(how))
  )
  if fd < 0: error_raise("openat2")
  return fd

libc.renameat2.argtypes = (ctypes.c_int ,ctypes.c_char_p ,ctypes.c_int ,ctypes.c_char_p ,ctypes.c_uint)

def renameat2(dirfd_old ,name_old ,dirfd_new ,name_new ,flags=0):
  if libc.renameat2(dirfd_old ,path_bytes(name_old) ,dirfd_new ,path_bytes(name_new) ,flags) != 0:
    error_raise("renameat2")


# ----------------------------------------
# statx: the mount id and the inode attributes, beside the usual fields

class Statx:
  """The fields of struct statx that Eanpi reads."""
  def __init__(self ,raw):
    (self.mask ,self.blksize ,self.attributes ,self.nlink ,self.uid ,self.gid ,self.mode) = struct.unpack_from("<IIQIIIH" ,raw ,0)
    (self.ino ,self.size ,self.blocks ,self.attributes_mask) = struct.unpack_from("<QQQQ" ,raw ,32)
    (self.dev_major ,self.dev_minor) = struct.unpack_from("<II" ,raw ,136)
    (self.mnt_id ,) = struct.unpack_from("<Q" ,raw ,144)

  def dev(self):
    return os.makedev(self.dev_major ,self.dev_minor)

  def is__immutable(self):
    return bool(self.attributes & STATX_ATTR_IMMUTABLE)

  def is__append_only(self):
    return bool(self.attributes & STATX_ATTR_APPEND)

libc.statx.argtypes = (ctypes.c_int ,ctypes.c_char_p ,ctypes.c_int ,ctypes.c_uint ,ctypes.c_void_p)

def statx(dirfd ,path=b"" ,flags=AT_SYMLINK_NOFOLLOW ,mask=STATX_BASIC_STATS | STATX_MNT_ID):
  """statx of path from dirfd, not following a link; given no path, of dirfd itself."""
  path = path_bytes(path)
  if path == b"": flags |= AT_EMPTY_PATH
  buffer = ctypes.create_string_buffer(256)
  if libc.statx(dirfd ,path ,flags ,mask ,buffer) != 0:
    error_raise("statx")
  return Statx(buffer.raw)


# ----------------------------------------
# changes made through a descriptor alone, which works on an O_PATH descriptor

libc.fchownat.argtypes = (ctypes.c_int ,ctypes.c_char_p ,ctypes.c_uint ,ctypes.c_uint ,ctypes.c_int)

def fchownat_descriptor(fd ,uid ,gid):
  """Gives the entry fd names the owner uid and group gid; -1 leaves one as it is."""
  if libc.fchownat(fd ,b"" ,ctypes.c_uint(uid & 0xffffffff) ,ctypes.c_uint(gid & 0xffffffff) ,AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW) != 0:
    error_raise("fchownat")

class Timespec(ctypes.Structure):
  _fields_ = [("tv_sec" ,ctypes.c_long) ,("tv_nsec" ,ctypes.c_long)]

libc.utimensat.argtypes = (ctypes.c_int ,ctypes.c_char_p ,ctypes.c_void_p ,ctypes.c_int)

def utimensat_descriptor(fd ,atime ,mtime):
  """Sets the times of the entry fd names. Each time is (seconds ,nanoseconds),
  or UTIME_NOW or UTIME_OMIT."""
  def timespec(t):
    if t in (UTIME_NOW ,UTIME_OMIT): return Timespec(0 ,t)
    return Timespec(t[0] ,t[1])
  array = (Timespec * 2)(timespec(atime) ,timespec(mtime))
  if libc.utimensat(fd ,b"" ,array ,AT_EMPTY_PATH | AT_SYMLINK_NOFOLLOW) != 0:
    error_raise("utimensat")

libc.fallocate.argtypes = (ctypes.c_int ,ctypes.c_int ,ctypes.c_int64 ,ctypes.c_int64)

def fallocate(fd ,mode ,offset ,length):
  if libc.fallocate(fd ,mode ,offset ,length) != 0:
    error_raise("fallocate")


# ----------------------------------------
# clone

def clone_file(fd_destination ,fd_source):
  """Makes fd_destination share the extents of fd_source, by FICLONE.
  Raises OSError when the file system does not share extents."""
  fcntl.ioctl(fd_destination ,FICLONE ,fd_source)

ERRNO_CLONE_UNSUPPORTED = (errno.EOPNOTSUPP ,errno.ENOTTY ,errno.EXDEV ,errno.EINVAL ,errno.ENOSYS)
