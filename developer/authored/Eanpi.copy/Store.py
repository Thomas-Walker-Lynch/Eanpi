# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Store

Operations on a store through descriptors, under the resolution rules:

  1. Every node keeps an O_PATH descriptor on its entry, so a node is never
     found again by its path.
  2. A request names an entry by a parent and one name. A name holding '/',
     or that is empty, '.' or '..', is refused with EINVAL. The entry is
     reached by the parent's descriptor and the name, never following a
     symbolic link.
  3. A path given on the control socket is resolved from the store's root by
     openat2, beneath the root, through no link, magic link or mount.
  4. A file is opened for reading or writing from its node's descriptor,
     through /proc/self/fd/<descriptor>.

Names and paths are bytes.
"""

import os ,stat ,errno

import Kernel

RESOLVE_CONTROL = Kernel.RESOLVE_BENEATH | Kernel.RESOLVE_NO_SYMLINKS | Kernel.RESOLVE_NO_MAGICLINKS | Kernel.RESOLVE_NO_XDEV


def name__check(name):
  """Raises EINVAL for a name that is not one component."""
  if not name or name in (b"." ,b"..") or b"/" in name or b"\0" in name:
    raise OSError(errno.EINVAL ,f"not one name: {name!r}")
  return name

def path__proc(fd):
  return f"/proc/self/fd/{fd}".encode()

def entry__open(fd_parent ,name):
  """An O_PATH descriptor on the entry name in the directory fd_parent,
  not following a link."""
  name__check(name)
  return os.open(name ,os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=fd_parent)

def entry__stat(fd_parent ,name):
  name__check(name)
  return os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)

def descriptor__stat(fd):
  return os.stat(fd)

def directory__open(fd ,flags=os.O_RDONLY):
  """A descriptor on the directory fd names, open for listing."""
  return os.open(path__proc(fd) ,flags | os.O_DIRECTORY | os.O_CLOEXEC)

def directory__open_child(fd_parent ,name):
  """A listing descriptor on the directory name in fd_parent, not following a link."""
  name__check(name)
  return os.open(name ,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=fd_parent)

def file__open(fd ,flags):
  """Opens the file the O_PATH descriptor fd names, with the flags a request
  gave, less O_CREAT, O_EXCL, O_NOFOLLOW and O_NOCTTY."""
  flags &= ~(os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NOCTTY)
  return os.open(path__proc(fd) ,flags | os.O_CLOEXEC)

def path__split(path):
  """The components of a relative path, refusing an absolute path, an empty
  one, and '.' or '..' anywhere in it."""
  path = os.fsencode(path)
  if path.startswith(b"/"):
    raise OSError(errno.EINVAL ,f"path is to be relative to the store: {path!r}")
  list_part = [p for p in path.split(b"/") if p != b""]
  for p in list_part:
    if p in (b"." ,b".."):
      raise OSError(errno.EINVAL ,f"'.' and '..' are not taken in a path: {path!r}")
  return list_part

def path__normal(path):
  return b"/".join(path__split(path))

def path__resolve(fd_root ,path ,flags=os.O_PATH | os.O_NOFOLLOW):
  """A descriptor on path, resolved from the store's root fd_root beneath
  it, through no link and into no other file system. An empty path is the
  root itself."""
  path = path__normal(path)
  if path == b"": path = b"."
  return Kernel.openat2(fd_root ,path ,flags ,0 ,RESOLVE_CONTROL)

def parent__resolve(fd_root ,path):
  """(directory descriptor ,name) for the last component of path, the
  directory resolved as path__resolve does."""
  list_part = path__split(path)
  if not list_part:
    raise OSError(errno.EINVAL ,"the store's root is not an item")
  fd = path__resolve(fd_root ,b"/".join(list_part[:-1]) ,os.O_PATH | os.O_DIRECTORY)
  return fd ,list_part[-1]

def list__name(fd_directory):
  """The names in a directory, sorted, from a descriptor that names it."""
  fd = directory__open(fd_directory)
  try:
    return sorted(os.fsencode(n) for n in os.listdir(fd))
  finally:
    os.close(fd)

def tree__delete(fd_parent ,name):
  """Deletes the entry name in fd_parent and everything below it, following
  no link. A missing entry is left as missing."""
  try:
    st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
  except FileNotFoundError:
    return
  if stat.S_ISDIR(st.st_mode):
    fd = directory__open_child(fd_parent ,name)
    try:
      for child in os.listdir(fd):
        tree__delete(fd ,os.fsencode(child))
    finally:
      os.close(fd)
    os.rmdir(name ,dir_fd=fd_parent)
  else:
    os.unlink(name ,dir_fd=fd_parent)

def directory__fsync(fd):
  fd_list = directory__open(fd)
  try:
    os.fsync(fd_list)
  finally:
    os.close(fd_list)
