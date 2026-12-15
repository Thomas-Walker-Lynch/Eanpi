# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Protocol

The FUSE wire format: the opcodes, the structure of each request and reply,
and functions that unpack a request and pack a reply, and the reverse, so a
test can pack a request as the kernel does and read a reply as the kernel
does. Pure functions on bytes, with no descriptor.

The structures are those of the kernel's include/uapi/linux/fuse.h for
protocol 7.39, little endian, as every architecture Linux runs FUSE on is.
A structure is given here by a struct format and the names of its fields,
in order; pack and unpack turn a dictionary into bytes and back.
"""

import struct

MAJOR = 7
MINOR = 39          # the protocol this module is written to
MINOR_LEAST = 31    # the oldest kernel protocol Eanpi accepts

ROOT_ID = 1

# ----------------------------------------
# opcodes

LOOKUP = 1
FORGET = 2
GETATTR = 3
SETATTR = 4
READLINK = 5
SYMLINK = 6
MKNOD = 8
MKDIR = 9
UNLINK = 10
RMDIR = 11
RENAME = 12
LINK = 13
OPEN = 14
READ = 15
WRITE = 16
STATFS = 17
RELEASE = 18
FSYNC = 20
SETXATTR = 21
GETXATTR = 22
LISTXATTR = 23
REMOVEXATTR = 24
FLUSH = 25
INIT = 26
OPENDIR = 27
READDIR = 28
RELEASEDIR = 29
FSYNCDIR = 30
GETLK = 31
SETLK = 32
SETLKW = 33
ACCESS = 34
CREATE = 35
INTERRUPT = 36
BMAP = 37
DESTROY = 38
IOCTL = 39
POLL = 40
BATCH_FORGET = 42
FALLOCATE = 43
READDIRPLUS = 44
RENAME2 = 45
LSEEK = 46
COPY_FILE_RANGE = 47
STATX = 52

NAME_OF_OPCODE = {value: name for name ,value in globals().items() if name.isupper() and isinstance(value ,int) and 0 < value < 100 and name not in ("MAJOR" ,"MINOR" ,"MINOR_LEAST" ,"ROOT_ID")}

# ----------------------------------------
# flags

FATTR_MODE = 1 << 0
FATTR_UID = 1 << 1
FATTR_GID = 1 << 2
FATTR_SIZE = 1 << 3
FATTR_ATIME = 1 << 4
FATTR_MTIME = 1 << 5
FATTR_FH = 1 << 6
FATTR_ATIME_NOW = 1 << 7
FATTR_MTIME_NOW = 1 << 8
FATTR_LOCKOWNER = 1 << 9
FATTR_CTIME = 1 << 10
FATTR_KILL_SUIDGID = 1 << 11

FOPEN_DIRECT_IO = 1 << 0
FOPEN_KEEP_CACHE = 1 << 1
FOPEN_CACHE_DIR = 1 << 3

INIT_ASYNC_READ = 1 << 0
INIT_POSIX_LOCKS = 1 << 1
INIT_ATOMIC_O_TRUNC = 1 << 3
INIT_BIG_WRITES = 1 << 5
INIT_DONT_MASK = 1 << 6
INIT_WRITEBACK_CACHE = 1 << 16

GETATTR_FH = 1 << 0
FSYNC_FDATASYNC = 1 << 0

# ----------------------------------------
# structures: name -> (format ,field names)

STRUCT = {
  "in_header": ("<IIQQIIIHH" ,("len" ,"opcode" ,"unique" ,"nodeid" ,"uid" ,"gid" ,"pid" ,"total_extlen" ,"padding"))
  ,"out_header": ("<IiQ" ,("len" ,"error" ,"unique"))
  ,"attr": ("<QQQQQQIIIIIIIIII" ,("ino" ,"size" ,"blocks" ,"atime" ,"mtime" ,"ctime" ,"atimensec" ,"mtimensec" ,"ctimensec" ,"mode" ,"nlink" ,"uid" ,"gid" ,"rdev" ,"blksize" ,"flags"))
  ,"entry_out": ("<QQQQII" ,("nodeid" ,"generation" ,"entry_valid" ,"attr_valid" ,"entry_valid_nsec" ,"attr_valid_nsec"))
  ,"attr_out": ("<QII" ,("attr_valid" ,"attr_valid_nsec" ,"dummy"))
  ,"forget_in": ("<Q" ,("nlookup" ,))
  ,"forget_one": ("<QQ" ,("nodeid" ,"nlookup"))
  ,"batch_forget_in": ("<II" ,("count" ,"dummy"))
  ,"getattr_in": ("<IIQ" ,("getattr_flags" ,"dummy" ,"fh"))
  ,"setattr_in": ("<IIQQQQQQIIIIIIII" ,("valid" ,"padding" ,"fh" ,"size" ,"lock_owner" ,"atime" ,"mtime" ,"ctime" ,"atimensec" ,"mtimensec" ,"ctimensec" ,"mode" ,"unused4" ,"uid" ,"gid" ,"unused5"))
  ,"mknod_in": ("<IIII" ,("mode" ,"rdev" ,"umask" ,"padding"))
  ,"mkdir_in": ("<II" ,("mode" ,"umask"))
  ,"rename_in": ("<Q" ,("newdir" ,))
  ,"rename2_in": ("<QII" ,("newdir" ,"flags" ,"padding"))
  ,"link_in": ("<Q" ,("oldnodeid" ,))
  ,"open_in": ("<II" ,("flags" ,"open_flags"))
  ,"create_in": ("<IIII" ,("flags" ,"mode" ,"umask" ,"open_flags"))
  ,"open_out": ("<QII" ,("fh" ,"open_flags" ,"padding"))
  ,"release_in": ("<QIIQ" ,("fh" ,"flags" ,"release_flags" ,"lock_owner"))
  ,"flush_in": ("<QIIQ" ,("fh" ,"unused" ,"padding" ,"lock_owner"))
  ,"read_in": ("<QQIIQII" ,("fh" ,"offset" ,"size" ,"read_flags" ,"lock_owner" ,"flags" ,"padding"))
  ,"write_in": ("<QQIIQII" ,("fh" ,"offset" ,"size" ,"write_flags" ,"lock_owner" ,"flags" ,"padding"))
  ,"write_out": ("<II" ,("size" ,"padding"))
  ,"statfs_out": ("<QQQQQIIII6I" ,("blocks" ,"bfree" ,"bavail" ,"files" ,"ffree" ,"bsize" ,"namelen" ,"frsize" ,"padding" ,"spare0" ,"spare1" ,"spare2" ,"spare3" ,"spare4" ,"spare5"))
  ,"fsync_in": ("<QII" ,("fh" ,"fsync_flags" ,"padding"))
  ,"setxattr_in": ("<II" ,("size" ,"flags"))
  ,"getxattr_in": ("<II" ,("size" ,"padding"))
  ,"getxattr_out": ("<II" ,("size" ,"padding"))
  ,"access_in": ("<II" ,("mask" ,"padding"))
  ,"init_in": ("<IIIII11I" ,("major" ,"minor" ,"max_readahead" ,"flags" ,"flags2") + tuple(f"unused{i}" for i in range(11)))
  ,"init_out": ("<IIIIHHIIHHI7I" ,("major" ,"minor" ,"max_readahead" ,"flags" ,"max_background" ,"congestion_threshold" ,"max_write" ,"time_gran" ,"max_pages" ,"map_alignment" ,"flags2") + tuple(f"unused{i}" for i in range(7)))
  ,"interrupt_in": ("<Q" ,("unique" ,))
  ,"fallocate_in": ("<QQQII" ,("fh" ,"offset" ,"length" ,"mode" ,"padding"))
  ,"lseek_in": ("<QQII" ,("fh" ,"offset" ,"whence" ,"padding"))
  ,"lseek_out": ("<Q" ,("offset" ,))
  ,"dirent": ("<QQII" ,("ino" ,"off" ,"namelen" ,"type"))
}

def size(name):
  return struct.calcsize(STRUCT[name][0])

def pack(name ,**field):
  """The bytes of structure name, with the fields given; a field not given is 0."""
  format ,list_name = STRUCT[name]
  return struct.pack(format ,*[field.get(n ,0) for n in list_name])

def unpack(name ,data ,offset=0):
  """The fields of structure name read from data at offset, as a dictionary.
  Data shorter than the structure, as an older kernel sends, is padded with 0."""
  format ,list_name = STRUCT[name]
  need = struct.calcsize(format)
  chunk = bytes(data[offset:offset + need])
  if len(chunk) < need: chunk = chunk + bytes(need - len(chunk))
  return dict(zip(list_name ,struct.unpack(format ,chunk)))

# ----------------------------------------
# request bodies: opcode -> (structure or None ,count of names ,has data)
# Names are NUL terminated. Data follows the names; for WRITE and SETXATTR
# its length is the structure's size field.

BODY = {
  LOOKUP: (None ,1 ,False)
  ,FORGET: ("forget_in" ,0 ,False)
  ,GETATTR: ("getattr_in" ,0 ,False)
  ,SETATTR: ("setattr_in" ,0 ,False)
  ,READLINK: (None ,0 ,False)
  ,SYMLINK: (None ,2 ,False)
  ,MKNOD: ("mknod_in" ,1 ,False)
  ,MKDIR: ("mkdir_in" ,1 ,False)
  ,UNLINK: (None ,1 ,False)
  ,RMDIR: (None ,1 ,False)
  ,RENAME: ("rename_in" ,2 ,False)
  ,RENAME2: ("rename2_in" ,2 ,False)
  ,LINK: ("link_in" ,1 ,False)
  ,OPEN: ("open_in" ,0 ,False)
  ,READ: ("read_in" ,0 ,False)
  ,WRITE: ("write_in" ,0 ,True)
  ,STATFS: (None ,0 ,False)
  ,RELEASE: ("release_in" ,0 ,False)
  ,FSYNC: ("fsync_in" ,0 ,False)
  ,SETXATTR: ("setxattr_in" ,1 ,True)
  ,GETXATTR: ("getxattr_in" ,1 ,False)
  ,LISTXATTR: ("getxattr_in" ,0 ,False)
  ,REMOVEXATTR: (None ,1 ,False)
  ,FLUSH: ("flush_in" ,0 ,False)
  ,INIT: ("init_in" ,0 ,False)
  ,OPENDIR: ("open_in" ,0 ,False)
  ,READDIR: ("read_in" ,0 ,False)
  ,RELEASEDIR: ("release_in" ,0 ,False)
  ,FSYNCDIR: ("fsync_in" ,0 ,False)
  ,ACCESS: ("access_in" ,0 ,False)
  ,CREATE: ("create_in" ,1 ,False)
  ,INTERRUPT: ("interrupt_in" ,0 ,False)
  ,DESTROY: (None ,0 ,False)
  ,BATCH_FORGET: ("batch_forget_in" ,0 ,False)
  ,FALLOCATE: ("fallocate_in" ,0 ,False)
  ,LSEEK: ("lseek_in" ,0 ,False)
}


class Request:
  """A request as the server reads it: the header's fields as attributes,
  the body's structure as field, its names as list_name, and its data."""

  def __init__(self ,header ,field ,list_name ,data ,list_forget=()):
    self.length = header["len"]
    self.opcode = header["opcode"]
    self.unique = header["unique"]
    self.nodeid = header["nodeid"]
    self.uid = header["uid"]
    self.gid = header["gid"]
    self.pid = header["pid"]
    self.field = field
    self.list_name = list_name
    self.data = data
    self.list_forget = list(list_forget)

  def opcode_name(self):
    return NAME_OF_OPCODE.get(self.opcode ,str(self.opcode))


def request__unpack(data):
  """The Request in data, as read from /dev/fuse. A body the module does not
  know is kept whole, as data."""
  data = bytes(data)
  header = unpack("in_header" ,data)
  offset = size("in_header") + 8 * header["total_extlen"]
  end = min(header["len"] ,len(data))
  body = data[offset:end]
  if header["opcode"] not in BODY:
    return Request(header ,{} ,[] ,body)
  name_struct ,count_name ,has_data = BODY[header["opcode"]]
  field = {}
  at = 0
  if name_struct is not None:
    field = unpack(name_struct ,body)
    at = size(name_struct)
    if name_struct == "init_in" and len(body) < at: at = len(body)
  list_forget = []
  if header["opcode"] == BATCH_FORGET:
    for i in range(field["count"]):
      list_forget.append(unpack("forget_one" ,body ,at + 16 * i))
    return Request(header ,field ,[] ,b"" ,list_forget)
  list_name = []
  for i in range(count_name):
    end_name = body.find(b"\0" ,at)
    if end_name < 0: end_name = len(body)
    list_name.append(body[at:end_name])
    at = end_name + 1
  extra = b""
  if has_data:
    count_data = field.get("size" ,len(body) - at)
    extra = body[at:at + count_data]
  return Request(header ,field ,list_name ,extra)


def request__pack(opcode ,unique ,nodeid ,uid=0 ,gid=0 ,pid=0 ,field=None ,list_name=() ,data=b"" ,list_forget=()):
  """The bytes the kernel would send for a request: the reverse of request__unpack."""
  field = dict(field or {})
  name_struct ,count_name ,has_data = BODY.get(opcode ,(None ,0 ,False))
  if opcode == WRITE or opcode == SETXATTR:
    field.setdefault("size" ,len(data))
  if opcode == BATCH_FORGET:
    field["count"] = len(list_forget)
  body = pack(name_struct ,**field) if name_struct else b""
  for one in list_forget:
    body += pack("forget_one" ,**one)
  for name in list_name:
    body += bytes(name) + b"\0"
  body += data
  header = pack("in_header" ,len=size("in_header") + len(body) ,opcode=opcode ,unique=unique ,nodeid=nodeid ,uid=uid ,gid=gid ,pid=pid)
  return header + body

# ----------------------------------------
# replies

def reply__pack(unique ,payload=b"" ,error=0):
  """A reply: error is 0, or a positive errno, which the header carries negated."""
  if error: payload = b""
  return pack("out_header" ,len=size("out_header") + len(payload) ,error=-error ,unique=unique) + payload

def reply__unpack(data):
  """(header fields ,payload) of a reply."""
  header = unpack("out_header" ,data)
  return header ,bytes(data[size("out_header"):header["len"]])

def attr__pack(**field):
  return pack("attr" ,**field)

def entry__pack(nodeid ,attr ,generation=0):
  """An entry_out with both timeouts 0, and its attributes."""
  return pack("entry_out" ,nodeid=nodeid ,generation=generation) + attr__pack(**attr)

def entry__unpack(payload):
  return unpack("entry_out" ,payload) ,unpack("attr" ,payload ,size("entry_out"))

def attr_out__pack(attr):
  return pack("attr_out") + attr__pack(**attr)

def attr_out__unpack(payload):
  return unpack("attr_out" ,payload) ,unpack("attr" ,payload ,size("attr_out"))

DT_UNKNOWN = 0
DT_FIFO = 1
DT_CHR = 2
DT_DIR = 4
DT_BLK = 6
DT_REG = 8
DT_LNK = 10
DT_SOCK = 12

def dirent__pack(ino ,off ,type ,name):
  """One directory entry, padded to a multiple of 8 bytes."""
  record = pack("dirent" ,ino=ino ,off=off ,namelen=len(name) ,type=type) + bytes(name)
  return record + bytes((-len(record)) % 8)

def dirent__unpack(payload):
  """The entries of a READDIR reply, as a list of (ino ,off ,type ,name)."""
  result = []
  at = 0
  while at + size("dirent") <= len(payload):
    field = unpack("dirent" ,payload ,at)
    start = at + size("dirent")
    name = payload[start:start + field["namelen"]]
    result.append((field["ino"] ,field["off"] ,field["type"] ,bytes(name)))
    at += (size("dirent") + field["namelen"] + 7) & ~7
  return result
