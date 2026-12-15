# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Operation

One function for each FUSE opcode Eanpi serves, given a mount and a
request, returning the reply's payload. dispatch wraps the payload in a
reply, turns an OSError into an error reply, and answers ENOSYS for an
opcode not served.

The kernel has decided permission before a request reaches the server
(default_permissions), so an operation carries the request out on the right
entry and no other, by the resolution rules of Store, and does not check
permission again. The server acts on the store under root, so its umask is
0, and an entry it makes is given its owner and group before the reply.

Presentation follows an idmapped mount:
  1. Owners are presented through the id maps, an id the map does not carry
     as the overflow id, 65534.
  2. An entry is made with the outside uid and gid of the process that asked,
     translated to inside ids; one the map does not carry is answered
     EOVERFLOW. A new entry in a directory with the setgid bit takes the
     directory's group.
  3. A change of owner or group is translated the same way.
  4. Extended attributes of the user namespace are served; others, and
     access control lists, are answered EOPNOTSUPP.
  5. A device node is never made: MKNOD for one is answered EPERM.

Every reply that gives a node gives an entry timeout and an attribute
timeout of 0, and no open reply sets FOPEN_KEEP_CACHE or FOPEN_CACHE_DIR,
so the kernel answers nothing from its cache that a hold would have held.
"""

import os ,stat ,errno

import Kernel
import Protocol as P
import Store

NO_REPLY = object()
MAX_WRITE = 128 * 1024
SIZE_READ_BUFFER = MAX_WRITE + 8192

PREFIX_XATTR_SERVED = b"user."
XATTR_CREATE = 1
XATTR_REPLACE = 2


# ----------------------------------------
# helpers

def node__get(mount ,nodeid):
  """The node with nodeid; ENOENT for a removed node, ESTALE for none."""
  node = mount.node_table.get(nodeid)
  if node is None: raise OSError(errno.ESTALE ,f"no node {nodeid}")
  if node.is__removed: raise OSError(errno.ENOENT ,"removed by a transfer")
  return node

def directory__get(mount ,nodeid):
  node = node__get(mount ,nodeid)
  if not node.is__directory(): raise OSError(errno.ENOTDIR ,"not a directory")
  return node

def handle__get(mount ,fh):
  handle = mount.handle_table.get(fh)
  if handle is None: raise OSError(errno.EBADF ,f"no handle {fh}")
  if handle.node.is__removed: raise OSError(errno.ENOENT ,"removed by a transfer")
  return handle

def time__split(ns):
  return (ns // 1_000_000_000) & 0xffffffffffffffff ,ns % 1_000_000_000

def device__encode(rdev):
  """The kernel's new_encode_dev of a device number, as fuse_attr carries it."""
  major ,minor = os.major(rdev) ,os.minor(rdev)
  return ((minor & 0xff) | (major << 8) | ((minor & ~0xff) << 12)) & 0xffffffff

def attr__of(mount ,st):
  """The attributes presented for st, owners through the id maps."""
  atime ,atimensec = time__split(st.st_atime_ns)
  mtime ,mtimensec = time__split(st.st_mtime_ns)
  ctime ,ctimensec = time__split(st.st_ctime_ns)
  return dict(
    ino=st.st_ino ,size=st.st_size ,blocks=st.st_blocks
    ,atime=atime ,mtime=mtime ,ctime=ctime
    ,atimensec=atimensec ,mtimensec=mtimensec ,ctimensec=ctimensec
    ,mode=st.st_mode ,nlink=st.st_nlink
    ,uid=mount.uid_map.outside__presented(st.st_uid)
    ,gid=mount.gid_map.outside__presented(st.st_gid)
    ,rdev=device__encode(st.st_rdev) ,blksize=st.st_blksize
  )

def entry__reply(mount ,fd_parent ,name):
  """The entry reply for name in fd_parent, finding or making its node."""
  fd = Store.entry__open(fd_parent ,name)
  try:
    st = os.stat(fd)
  except BaseException:
    os.close(fd)
    raise
  node = mount.node_table.node__found(fd ,st)
  return P.entry__pack(node.id ,attr__of(mount ,st))

def owner__inside(mount ,request ,parent):
  """(uid ,gid) inside, for an entry the request makes in parent: the
  caller's ids through the maps, EOVERFLOW when either is not carried;
  the group is parent's when parent has the setgid bit."""
  uid = mount.uid_map.inside__of(request.uid)
  gid = mount.gid_map.inside__of(request.gid)
  if uid is None or gid is None:
    raise OSError(errno.EOVERFLOW ,"the caller's uid or gid is not in the mount's id map")
  st_parent = os.stat(parent.fd)
  if st_parent.st_mode & stat.S_ISGID: gid = st_parent.st_gid
  return uid ,gid

def made__own(fd_parent ,name ,uid ,gid ,mode):
  """Gives a new entry its owner and group, then its exact mode where a
  change of owner could have cleared a setuid or setgid bit. On failure the
  entry is removed."""
  try:
    os.chown(name ,uid ,gid ,dir_fd=fd_parent ,follow_symlinks=False)
    if mode is not None and mode & 0o7000:
      fd = Store.entry__open(fd_parent ,name)
      try:
        os.chmod(Store.path__proc(fd) ,mode & 0o7777)
      finally:
        os.close(fd)
  except BaseException:
    try:
      st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
      if stat.S_ISDIR(st.st_mode): os.rmdir(name ,dir_fd=fd_parent)
      else: os.unlink(name ,dir_fd=fd_parent)
    except OSError:
      pass
    raise


# ----------------------------------------
# the session

def operation__init(mount ,request):
  f = request.field
  if f["major"] < P.MAJOR:
    raise OSError(errno.EPROTO ,f"kernel protocol {f['major']}.{f['minor']}")
  minor = P.MINOR if f["major"] > P.MAJOR else min(f["minor"] ,P.MINOR)
  if minor < P.MINOR_LEAST:
    raise OSError(errno.EPROTO ,f"kernel protocol 7.{minor} is older than 7.{P.MINOR_LEAST}")
  mount.minor = minor
  flags = f["flags"] & (P.INIT_BIG_WRITES | P.INIT_ATOMIC_O_TRUNC)
  return P.pack(
    "init_out" ,major=P.MAJOR ,minor=minor ,max_readahead=f["max_readahead"]
    ,flags=flags ,max_write=MAX_WRITE ,time_gran=1
  )

def operation__destroy(mount ,request):
  return b""


# ----------------------------------------
# names and attributes

def operation__lookup(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  return entry__reply(mount ,parent.fd ,Store.name__check(request.list_name[0]))

def operation__forget(mount ,request):
  mount.node_table.forget(request.nodeid ,request.field["nlookup"])
  return NO_REPLY

def operation__batch_forget(mount ,request):
  for one in request.list_forget:
    mount.node_table.forget(one["nodeid"] ,one["nlookup"])
  return NO_REPLY

def operation__getattr(mount ,request):
  node = node__get(mount ,request.nodeid)
  f = request.field
  st = None
  if f.get("getattr_flags" ,0) & P.GETATTR_FH:
    handle = mount.handle_table.get(f["fh"])
    if handle is not None: st = os.stat(handle.fd)
  if st is None: st = os.stat(node.fd)
  return P.attr_out__pack(attr__of(mount ,st))

def operation__setattr(mount ,request):
  node = node__get(mount ,request.nodeid)
  f = request.field
  valid = f["valid"]
  fd_handle = None
  if valid & P.FATTR_FH:
    handle = mount.handle_table.get(f["fh"])
    if handle is not None: fd_handle = handle.fd
  if valid & (P.FATTR_UID | P.FATTR_GID):
    uid = gid = -1
    if valid & P.FATTR_UID:
      uid = mount.uid_map.inside__of(f["uid"])
      if uid is None: raise OSError(errno.EOVERFLOW ,"uid not in the mount's id map")
    if valid & P.FATTR_GID:
      gid = mount.gid_map.inside__of(f["gid"])
      if gid is None: raise OSError(errno.EOVERFLOW ,"gid not in the mount's id map")
    Kernel.fchownat_descriptor(node.fd ,uid ,gid)
  if valid & P.FATTR_MODE and not node.is__link():
    os.chmod(Store.path__proc(node.fd) ,f["mode"] & 0o7777)
  if valid & P.FATTR_SIZE:
    if fd_handle is not None: os.ftruncate(fd_handle ,f["size"])
    else: os.truncate(Store.path__proc(node.fd) ,f["size"])
  if valid & (P.FATTR_ATIME | P.FATTR_MTIME):
    atime = mtime = Kernel.UTIME_OMIT
    if valid & P.FATTR_ATIME:
      atime = Kernel.UTIME_NOW if valid & P.FATTR_ATIME_NOW else (f["atime"] ,f["atimensec"])
    if valid & P.FATTR_MTIME:
      mtime = Kernel.UTIME_NOW if valid & P.FATTR_MTIME_NOW else (f["mtime"] ,f["mtimensec"])
    Kernel.utimensat_descriptor(node.fd ,atime ,mtime)
  st = os.stat(fd_handle) if fd_handle is not None else os.stat(node.fd)
  return P.attr_out__pack(attr__of(mount ,st))

def operation__readlink(mount ,request):
  node = node__get(mount ,request.nodeid)
  if not node.is__link(): raise OSError(errno.EINVAL ,"not a symbolic link")
  return os.readlink(b"" ,dir_fd=node.fd)

def operation__statfs(mount ,request):
  s = os.statvfs(mount.fd_root)
  return P.pack(
    "statfs_out" ,blocks=s.f_blocks ,bfree=s.f_bfree ,bavail=s.f_bavail ,files=s.f_files
    ,ffree=s.f_ffree ,bsize=s.f_bsize ,namelen=s.f_namemax ,frsize=s.f_frsize
  )

def operation__access(mount ,request):
  node__get(mount ,request.nodeid)
  return b""


# ----------------------------------------
# making and removing entries

def operation__mknod(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  name = Store.name__check(request.list_name[0])
  mode = request.field["mode"]
  if stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
    raise OSError(errno.EPERM ,"device nodes are not made")
  if not (stat.S_ISREG(mode) or stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
    raise OSError(errno.EINVAL ,"unknown file type")
  uid ,gid = owner__inside(mount ,request ,parent)
  os.mknod(name ,mode ,0 ,dir_fd=parent.fd)
  made__own(parent.fd ,name ,uid ,gid ,mode)
  return entry__reply(mount ,parent.fd ,name)

def operation__mkdir(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  name = Store.name__check(request.list_name[0])
  uid ,gid = owner__inside(mount ,request ,parent)
  mode = request.field["mode"] & 0o7777
  if os.stat(parent.fd).st_mode & stat.S_ISGID: mode |= stat.S_ISGID
  os.mkdir(name ,mode ,dir_fd=parent.fd)
  made__own(parent.fd ,name ,uid ,gid ,mode)
  return entry__reply(mount ,parent.fd ,name)

def operation__symlink(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  name = Store.name__check(request.list_name[0])
  target = request.list_name[1]
  uid ,gid = owner__inside(mount ,request ,parent)
  os.symlink(target ,name ,dir_fd=parent.fd)
  made__own(parent.fd ,name ,uid ,gid ,None)
  return entry__reply(mount ,parent.fd ,name)

def operation__link(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  node = node__get(mount ,request.field["oldnodeid"])
  name = Store.name__check(request.list_name[0])
  owner__inside(mount ,request ,parent)
  os.link(Store.path__proc(node.fd) ,name ,dst_dir_fd=parent.fd ,follow_symlinks=True)
  return entry__reply(mount ,parent.fd ,name)

def operation__unlink(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  os.unlink(Store.name__check(request.list_name[0]) ,dir_fd=parent.fd)
  return b""

def operation__rmdir(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  os.rmdir(Store.name__check(request.list_name[0]) ,dir_fd=parent.fd)
  return b""

def operation__rename(mount ,request):
  flags = request.field.get("flags" ,0)
  if flags & Kernel.RENAME_WHITEOUT or flags & ~(Kernel.RENAME_NOREPLACE | Kernel.RENAME_EXCHANGE):
    raise OSError(errno.EINVAL ,"RENAME_WHITEOUT is not served")
  parent_old = directory__get(mount ,request.nodeid)
  parent_new = directory__get(mount ,request.field["newdir"])
  name_old = Store.name__check(request.list_name[0])
  name_new = Store.name__check(request.list_name[1])
  Kernel.renameat2(parent_old.fd ,name_old ,parent_new.fd ,name_new ,flags)
  return b""


# ----------------------------------------
# files

def operation__open(mount ,request):
  node = node__get(mount ,request.nodeid)
  flags = request.field["flags"]
  fd = Store.file__open(node.fd ,flags)
  handle = mount.handle_table.make(node ,fd ,flags ,request.pid ,request.uid)
  return P.pack("open_out" ,fh=handle.fh ,open_flags=0)

def operation__create(mount ,request):
  parent = directory__get(mount ,request.nodeid)
  name = Store.name__check(request.list_name[0])
  f = request.field
  uid ,gid = owner__inside(mount ,request ,parent)
  flags = f["flags"] & ~(os.O_NOCTTY)
  mode = f["mode"] & 0o7777
  try:
    fd = os.open(name ,flags | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC ,mode ,dir_fd=parent.fd)
    is__made = True
  except FileExistsError:
    # an entry already there is opened as OPEN would, and keeps its owner
    if flags & os.O_EXCL: raise
    fd = os.open(name ,(flags & ~os.O_CREAT) | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=parent.fd)
    is__made = False
  try:
    if is__made: made__own(parent.fd ,name ,uid ,gid ,mode)
    reply_entry = entry__reply(mount ,parent.fd ,name)
  except BaseException:
    os.close(fd)
    raise
  node = mount.node_table.get(P.unpack("entry_out" ,reply_entry)["nodeid"])
  handle = mount.handle_table.make(node ,fd ,flags ,request.pid ,request.uid)
  return reply_entry + P.pack("open_out" ,fh=handle.fh ,open_flags=0)

def operation__read(mount ,request):
  f = request.field
  handle = handle__get(mount ,f["fh"])
  return os.pread(handle.fd ,f["size"] ,f["offset"])

def operation__write(mount ,request):
  f = request.field
  handle = handle__get(mount ,f["fh"])
  count = os.pwrite(handle.fd ,request.data ,f["offset"])
  return P.pack("write_out" ,size=count)

def operation__flush(mount ,request):
  handle__get(mount ,request.field["fh"])
  return b""

def operation__release(mount ,request):
  mount.handle_table.end(request.field["fh"])
  return b""

def operation__fsync(mount ,request):
  f = request.field
  handle = handle__get(mount ,f["fh"])
  if f["fsync_flags"] & P.FSYNC_FDATASYNC: os.fdatasync(handle.fd)
  else: os.fsync(handle.fd)
  return b""

def operation__fallocate(mount ,request):
  f = request.field
  handle = handle__get(mount ,f["fh"])
  Kernel.fallocate(handle.fd ,f["mode"] ,f["offset"] ,f["length"])
  return b""

def operation__lseek(mount ,request):
  f = request.field
  handle = handle__get(mount ,f["fh"])
  return P.pack("lseek_out" ,offset=os.lseek(handle.fd ,f["offset"] ,f["whence"]))


# ----------------------------------------
# directories

def operation__opendir(mount ,request):
  node = directory__get(mount ,request.nodeid)
  fd = Store.directory__open(node.fd)
  handle = mount.handle_table.make(node ,fd ,request.field["flags"] ,request.pid ,request.uid ,True)
  return P.pack("open_out" ,fh=handle.fh ,open_flags=0)

def dirent__type(entry):
  try:
    if entry.is_symlink(): return P.DT_LNK
    if entry.is_dir(follow_symlinks=False): return P.DT_DIR
    if entry.is_file(follow_symlinks=False): return P.DT_REG
    kind = stat.S_IFMT(entry.stat(follow_symlinks=False).st_mode)
  except OSError:
    return P.DT_UNKNOWN
  return {stat.S_IFIFO: P.DT_FIFO ,stat.S_IFSOCK: P.DT_SOCK ,stat.S_IFCHR: P.DT_CHR ,stat.S_IFBLK: P.DT_BLK}.get(kind ,P.DT_UNKNOWN)

def directory__listing(handle):
  """(ino ,type ,name) of each entry, '.' and '..' first, the rest sorted."""
  ino = os.stat(handle.node.fd).st_ino
  result = [(ino ,P.DT_DIR ,b".") ,(ino ,P.DT_DIR ,b"..")]
  fd = Store.directory__open(handle.node.fd)
  try:
    with os.scandir(fd) as iterator:
      list_entry = [(e.inode() ,dirent__type(e) ,os.fsencode(e.name)) for e in iterator]
  finally:
    os.close(fd)
  return result + sorted(list_entry ,key=lambda e: e[2])

def operation__readdir(mount ,request):
  f = request.field
  handle = handle__get(mount ,f["fh"])
  offset ,size = f["offset"] ,f["size"]
  if handle.list_entry is None or offset == 0:
    handle.list_entry = directory__listing(handle)
  out = bytearray()
  for index in range(offset ,len(handle.list_entry)):
    ino ,type ,name = handle.list_entry[index]
    record = P.dirent__pack(ino ,index + 1 ,type ,name)
    if len(out) + len(record) > size: break
    out += record
  return bytes(out)

def operation__releasedir(mount ,request):
  mount.handle_table.end(request.field["fh"])
  return b""

def operation__fsyncdir(mount ,request):
  handle = handle__get(mount ,request.field["fh"])
  os.fsync(handle.fd)
  return b""


# ----------------------------------------
# extended attributes

def xattr__name(request):
  name = request.list_name[0]
  if not name.startswith(PREFIX_XATTR_SERVED):
    raise OSError(errno.EOPNOTSUPP ,"only the user namespace is served")
  return name

def operation__getxattr(mount ,request):
  node = node__get(mount ,request.nodeid)
  name = xattr__name(request)
  if node.is__link(): raise OSError(errno.ENODATA ,"no attribute")
  value = os.getxattr(Store.path__proc(node.fd) ,name)
  size = request.field["size"]
  if size == 0: return P.pack("getxattr_out" ,size=len(value))
  if len(value) > size: raise OSError(errno.ERANGE ,"buffer too small")
  return value

def operation__listxattr(mount ,request):
  node = node__get(mount ,request.nodeid)
  list_name = [] if node.is__link() else [os.fsencode(n) for n in os.listxattr(Store.path__proc(node.fd))]
  payload = b"".join(n + b"\0" for n in list_name if n.startswith(PREFIX_XATTR_SERVED))
  size = request.field["size"]
  if size == 0: return P.pack("getxattr_out" ,size=len(payload))
  if len(payload) > size: raise OSError(errno.ERANGE ,"buffer too small")
  return payload

def operation__setxattr(mount ,request):
  node = node__get(mount ,request.nodeid)
  name = xattr__name(request)
  if node.is__link(): raise OSError(errno.EPERM ,"no user attributes on a link")
  os.setxattr(Store.path__proc(node.fd) ,name ,request.data ,request.field["flags"] & (XATTR_CREATE | XATTR_REPLACE))
  return b""

def operation__removexattr(mount ,request):
  node = node__get(mount ,request.nodeid)
  name = xattr__name(request)
  if node.is__link(): raise OSError(errno.ENODATA ,"no attribute")
  os.removexattr(Store.path__proc(node.fd) ,name)
  return b""


# ----------------------------------------
# dispatch

TABLE = {
  P.INIT: operation__init
  ,P.DESTROY: operation__destroy
  ,P.LOOKUP: operation__lookup
  ,P.FORGET: operation__forget
  ,P.BATCH_FORGET: operation__batch_forget
  ,P.GETATTR: operation__getattr
  ,P.SETATTR: operation__setattr
  ,P.READLINK: operation__readlink
  ,P.SYMLINK: operation__symlink
  ,P.MKNOD: operation__mknod
  ,P.MKDIR: operation__mkdir
  ,P.UNLINK: operation__unlink
  ,P.RMDIR: operation__rmdir
  ,P.RENAME: operation__rename
  ,P.RENAME2: operation__rename
  ,P.LINK: operation__link
  ,P.OPEN: operation__open
  ,P.CREATE: operation__create
  ,P.READ: operation__read
  ,P.WRITE: operation__write
  ,P.FLUSH: operation__flush
  ,P.RELEASE: operation__release
  ,P.FSYNC: operation__fsync
  ,P.OPENDIR: operation__opendir
  ,P.READDIR: operation__readdir
  ,P.RELEASEDIR: operation__releasedir
  ,P.FSYNCDIR: operation__fsyncdir
  ,P.STATFS: operation__statfs
  ,P.ACCESS: operation__access
  ,P.SETXATTR: operation__setxattr
  ,P.GETXATTR: operation__getxattr
  ,P.LISTXATTR: operation__listxattr
  ,P.REMOVEXATTR: operation__removexattr
  ,P.FALLOCATE: operation__fallocate
  ,P.LSEEK: operation__lseek
}

OPCODE_GIVING_NODE = (P.LOOKUP ,P.CREATE ,P.MKNOD ,P.MKDIR ,P.SYMLINK ,P.LINK)

def dispatch(mount ,request):
  """The reply to request, as bytes, or None for a request with no reply.
  INTERRUPT is the server's to answer, and gets None here."""
  if request.opcode == P.INTERRUPT: return None
  function = TABLE.get(request.opcode)
  if function is None:
    return P.reply__pack(request.unique ,error=errno.ENOSYS)
  try:
    payload = function(mount ,request)
  except OSError as e:
    return P.reply__pack(request.unique ,error=e.errno or errno.EIO)
  except (IndexError ,KeyError):
    return P.reply__pack(request.unique ,error=errno.EINVAL)
  if payload is NO_REPLY: return None
  return P.reply__pack(request.unique ,payload)
