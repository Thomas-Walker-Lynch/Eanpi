#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Operation_0

Each opcode against a temporary store, through the server's dispatch, with
a ChannelRecord in place of /dev/fuse: presentation through the id maps,
ownership of entries made, the refusals an idmapped mount makes, lookup
counts and forgets, and a removed node answering ENOENT.
"""

import sys ,os ,stat ,errno

import Mosaic
import Fixture
import Protocol as P
import Server

U = Fixture.OUTSIDE_UID
G = Fixture.OUTSIDE_GID


def setup():
  place = Fixture.Place()
  server = Server.Server()
  mount ,channel ,store = Fixture.mount__record(place ,"store" ,server)
  client = Fixture.Client(server ,mount ,channel)
  client.init()
  return place ,server ,mount ,client ,store

def test_init_0(io):
  place = Fixture.Place()
  try:
    server = Server.Server()
    mount ,channel ,store = Fixture.mount__record(place ,"store" ,server)
    client = Fixture.Client(server ,mount ,channel)
    error ,init = client.init()
    error_old = client.call(P.INIT ,0 ,field=dict(major=7 ,minor=20 ,flags=0))[0]
    return Fixture.all__logged("test_init_0" ,[
      ("answered" ,error == 0)
      ,("protocol" ,(init["major"] ,init["minor"]) == (7 ,P.MINOR))
      ,("no writeback cache" ,init["flags"] & P.INIT_WRITEBACK_CACHE == 0)
      ,("big writes" ,init["flags"] & P.INIT_BIG_WRITES != 0)
      ,("max_write" ,init["max_write"] == 128 * 1024)
      ,("old protocol refused" ,error_old == errno.EPROTO)
    ])
  finally:
    place.close()

def test_presentation_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    with open(os.path.join(store ,"f") ,"w") as f: f.write("abc")
    os.mkdir(os.path.join(store ,"d"))
    is__root = os.geteuid() == 0
    if is__root: os.chown(os.path.join(store ,"d") ,4321 ,4321)
    error ,attr_root = client.getattr(1)
    error_f ,node_f ,attr_f = client.lookup(1 ,b"f")
    error_d ,node_d ,attr_d = client.lookup(1 ,b"d")
    error_none ,_ ,_ = client.lookup(1 ,b"none")
    return Fixture.all__logged("test_presentation_0" ,[
      ("root owner through the map" ,(attr_root["uid"] ,attr_root["gid"]) == (U ,G))
      ,("root is a directory" ,stat.S_ISDIR(attr_root["mode"]))
      ,("file found" ,error_f == 0 and node_f >= 2)
      ,("file owner" ,(attr_f["uid"] ,attr_f["gid"]) == (U ,G))
      ,("file size" ,attr_f["size"] == 3)
      ,("inode" ,attr_f["ino"] == os.stat(os.path.join(store ,"f")).st_ino)
      ,("not carried is overflow" ,(attr_d["uid"] ,attr_d["gid"]) == ((65534 ,65534) if is__root else (U ,G)))
      ,("missing" ,error_none == errno.ENOENT)
      ,("same inode same node" ,client.lookup(1 ,b"f")[1] == node_f)
    ])
  finally:
    place.close()

def test_make_owner_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    error_d ,node_d ,attr_d = client.mkdir(1 ,b"d" ,0o750)
    error_f ,node_f ,attr_f ,fh = client.create(node_d ,b"f" ,0o640)
    error_w ,count = client.write(node_f ,fh ,b"hello")
    error_r ,data = client.read(node_f ,fh)
    client.release(node_f ,fh)
    st_d = os.stat(os.path.join(store ,"d"))
    st_f = os.stat(os.path.join(store ,"d" ,"f"))
    error_overflow = client.mkdir(1 ,b"x" ,uid=Fixture.OUTSIDE_OTHER)[0]
    error_overflow_g = client.create(1 ,b"y" ,gid=Fixture.OUTSIDE_OTHER)[0]
    error_sym = client.entry(client.call(P.SYMLINK ,1 ,list_name=[b"l" ,b"d/f"]))
    error_rl ,target = client.call(P.READLINK ,error_sym[1])
    return Fixture.all__logged("test_make_owner_0" ,[
      ("mkdir" ,error_d == 0 and stat.S_ISDIR(attr_d["mode"]))
      ,("mkdir mode" ,stat.S_IMODE(st_d.st_mode) == 0o750)
      ,("mkdir inside owner" ,(st_d.st_uid ,st_d.st_gid) == Fixture.owner())
      ,("create" ,error_f == 0 and fh is not None)
      ,("create mode" ,stat.S_IMODE(st_f.st_mode) == 0o640)
      ,("create inside owner" ,(st_f.st_uid ,st_f.st_gid) == Fixture.owner())
      ,("presented owner" ,(attr_f["uid"] ,attr_f["gid"]) == (U ,G))
      ,("write" ,error_w == 0 and count == 5)
      ,("read" ,error_r == 0 and data == b"hello")
      ,("uid not carried" ,error_overflow == errno.EOVERFLOW and not os.path.exists(os.path.join(store ,"x")))
      ,("gid not carried" ,error_overflow_g == errno.EOVERFLOW and not os.path.exists(os.path.join(store ,"y")))
      ,("symlink" ,error_sym[0] == 0 and os.readlink(os.path.join(store ,"l")) == "d/f")
      ,("readlink" ,error_rl == 0 and target == b"d/f")
    ])
  finally:
    place.close()

def test_create_existing_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    path = os.path.join(store ,"f")
    with open(path ,"w") as f: f.write("there")
    os.chmod(path ,0o600)
    if os.geteuid() == 0: os.chown(path ,4321 ,4321)
    owner_before = (os.stat(path).st_uid ,os.stat(path).st_gid)
    error ,node ,attr ,fh = client.create(1 ,b"f" ,0o644)
    error_read ,data = client.read(node ,fh) if not error else (error ,None)
    error_excl = client.create(1 ,b"f" ,0o644 ,flags=os.O_RDWR | os.O_EXCL)[0]
    st = os.stat(path)
    return Fixture.all__logged("test_create_existing_0" ,[
      ("opened" ,error == 0 and error_read == 0 and data == b"there")
      ,("owner kept" ,(st.st_uid ,st.st_gid) == owner_before)
      ,("mode kept" ,stat.S_IMODE(st.st_mode) == 0o600)
      ,("O_EXCL refused" ,error_excl == errno.EEXIST)
    ])
  finally:
    place.close()

def test_setgid_directory_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    os.mkdir(os.path.join(store ,"shared"))
    os.chmod(os.path.join(store ,"shared") ,0o2775)
    if os.geteuid() == 0: os.chown(os.path.join(store ,"shared") ,os.geteuid() ,4444)
    gid_shared = os.stat(os.path.join(store ,"shared")).st_gid
    node = client.lookup(1 ,b"shared")[1]
    client.create(node ,b"f")
    error ,node_sub ,attr_sub = client.mkdir(node ,b"sub" ,0o755)
    st_f = os.stat(os.path.join(store ,"shared" ,"f"))
    st_sub = os.stat(os.path.join(store ,"shared" ,"sub"))
    return Fixture.all__logged("test_setgid_directory_0" ,[
      ("file takes the directory's group" ,st_f.st_gid == gid_shared)
      ,("directory takes the group" ,st_sub.st_gid == gid_shared)
      ,("directory keeps setgid" ,bool(st_sub.st_mode & stat.S_ISGID))
    ])
  finally:
    place.close()

def test_refusal_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    node_f = client.create(1 ,b"f")[1]
    error_chr = client.call(P.MKNOD ,1 ,field=dict(mode=stat.S_IFCHR | 0o644 ,rdev=os.makedev(1 ,3)) ,list_name=[b"null"])[0]
    error_fifo ,node_fifo ,attr_fifo = client.entry(client.call(P.MKNOD ,1 ,field=dict(mode=stat.S_IFIFO | 0o644) ,list_name=[b"pipe"]))
    error_trusted = client.call(P.SETXATTR ,node_f ,field=dict(flags=0) ,list_name=[b"trusted.k"] ,data=b"v")[0]
    error_acl = client.call(P.GETXATTR ,node_f ,field=dict(size=100) ,list_name=[b"system.posix_acl_access"])[0]
    error_user = client.call(P.SETXATTR ,node_f ,field=dict(flags=0) ,list_name=[b"user.k"] ,data=b"value")[0]
    error_size ,payload_size = client.call(P.GETXATTR ,node_f ,field=dict(size=0) ,list_name=[b"user.k"])
    error_get ,payload_get = client.call(P.GETXATTR ,node_f ,field=dict(size=100) ,list_name=[b"user.k"])
    error_list ,payload_list = client.call(P.LISTXATTR ,node_f ,field=dict(size=100))
    error_remove = client.call(P.REMOVEXATTR ,node_f ,list_name=[b"user.k"])[0]
    error_whiteout = client.call(P.RENAME2 ,1 ,field=dict(newdir=1 ,flags=4) ,list_name=[b"f" ,b"g"])[0]
    error_slash = client.call(P.LOOKUP ,1 ,list_name=[b"a/b"])[0]
    error_dotdot = client.call(P.MKDIR ,1 ,field=dict(mode=0o755) ,list_name=[b".."])[0]
    error_chown = client.call(P.SETATTR ,node_f ,field=dict(valid=P.FATTR_UID ,uid=Fixture.OUTSIDE_OTHER))[0]
    error_unknown = client.call(P.IOCTL ,node_f)[0]
    return Fixture.all__logged("test_refusal_0" ,[
      ("device node EPERM" ,error_chr == errno.EPERM and not os.path.lexists(os.path.join(store ,"null")))
      ,("named pipe made" ,error_fifo == 0 and stat.S_ISFIFO(os.lstat(os.path.join(store ,"pipe")).st_mode))
      ,("trusted EOPNOTSUPP" ,error_trusted == errno.EOPNOTSUPP)
      ,("ACL EOPNOTSUPP" ,error_acl == errno.EOPNOTSUPP)
      ,("user set" ,error_user == 0)
      ,("user size" ,error_size == 0 and P.unpack("getxattr_out" ,payload_size)["size"] == 5)
      ,("user get" ,error_get == 0 and payload_get == b"value")
      ,("user list" ,error_list == 0 and payload_list == b"user.k\0")
      ,("user remove" ,error_remove == 0 and os.listxattr(os.path.join(store ,"f")) == [])
      ,("whiteout EINVAL" ,error_whiteout == errno.EINVAL)
      ,("slash EINVAL" ,error_slash == errno.EINVAL)
      ,("dot dot EINVAL" ,error_dotdot == errno.EINVAL)
      ,("chown not carried EOVERFLOW" ,error_chown == errno.EOVERFLOW)
      ,("unknown opcode ENOSYS" ,error_unknown == errno.ENOSYS)
    ])
  finally:
    place.close()

def test_entry_change_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    node_f ,fh = client.create(1 ,b"f")[1:4:2]
    client.release(node_f ,fh)
    node_d = client.mkdir(1 ,b"d")[1]
    error_rename = client.call(P.RENAME ,1 ,field=dict(newdir=node_d) ,list_name=[b"f" ,b"g"])[0]
    is__renamed = os.path.exists(os.path.join(store ,"d" ,"g")) and not os.path.exists(os.path.join(store ,"f"))
    error_link ,node_link ,attr_link = client.entry(client.call(P.LINK ,1 ,field=dict(oldnodeid=node_f) ,list_name=[b"h"]))
    error_noreplace = client.call(P.RENAME2 ,1 ,field=dict(newdir=node_d ,flags=1) ,list_name=[b"h" ,b"g"])[0]
    client.mkdir(1 ,b"e")
    error_exchange = client.call(P.RENAME2 ,1 ,field=dict(newdir=1 ,flags=2) ,list_name=[b"d" ,b"e"])[0]
    error_set = client.call(P.SETATTR ,node_f ,field=dict(valid=P.FATTR_MODE | P.FATTR_MTIME | P.FATTR_SIZE ,mode=0o600 ,mtime=1000 ,mtimensec=5 ,size=7))[0]
    st = os.stat(os.path.join(store ,"h"))
    error_unlink = client.call(P.UNLINK ,1 ,list_name=[b"h"])[0]
    error_rmdir_full = client.call(P.RMDIR ,1 ,list_name=[b"e"])[0]
    error_names ,list_name = client.readdir(1)
    return Fixture.all__logged("test_entry_change_0" ,[
      ("rename" ,error_rename == 0 and is__renamed)
      ,("link gives the same node" ,error_link == 0 and node_link == node_f and attr_link["nlink"] == 2)
      ,("noreplace" ,error_noreplace == errno.EEXIST)
      ,("exchange" ,error_exchange == 0 and os.path.exists(os.path.join(store ,"e" ,"g")))
      ,("setattr" ,error_set == 0 and stat.S_IMODE(st.st_mode) == 0o600 and st.st_mtime_ns == 1000 * 10**9 + 5 and st.st_size == 7)
      ,("unlink" ,error_unlink == 0 and not os.path.exists(os.path.join(store ,"h")))
      ,("rmdir of a full directory" ,error_rmdir_full == errno.ENOTEMPTY)
      ,("readdir" ,error_names == 0 and list_name == [b"." ,b".." ,b"d" ,b"e"])
    ])
  finally:
    place.close()

def test_readdir_many_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    list_expected = sorted(f"name-{i:04d}".encode() for i in range(300))
    for name in list_expected:
      open(os.path.join(store ,os.fsdecode(name)) ,"w").close()
    error ,list_name = client.readdir(1)
    return Fixture.all__logged("test_readdir_many_0" ,[
      ("every entry, over several READDIR" ,error == 0 and list_name == [b"." ,b".."] + list_expected)
    ])
  finally:
    place.close()

def test_lookup_count_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    open(os.path.join(store ,"f") ,"w").close()
    node = client.lookup(1 ,b"f")[1]
    client.lookup(1 ,b"f")
    count_two = mount.node_table.get(node).count_lookup
    fd = mount.node_table.get(node).fd
    client.send(P.FORGET ,node ,field=dict(nlookup=1))
    still = mount.node_table.get(node) is not None
    client.send(P.BATCH_FORGET ,0 ,list_forget=[{"nodeid": node ,"nlookup": 1}])
    gone = mount.node_table.get(node) is None
    is__closed = False
    try:
      os.fstat(fd)
    except OSError:
      is__closed = True
    node_again = client.lookup(1 ,b"f")[1]
    reply_count = len(client.channel.list_reply)
    return Fixture.all__logged("test_lookup_count_0" ,[
      ("two lookups" ,count_two == 2)
      ,("forget of one keeps it" ,still)
      ,("batch forget drops it" ,gone)
      ,("its descriptor closed" ,is__closed)
      ,("forgets have no reply" ,reply_count == 0)
      ,("a new node after" ,node_again != node)
    ])
  finally:
    place.close()

def test_removed_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    os.mkdir(os.path.join(store ,"d"))
    open(os.path.join(store ,"d" ,"f") ,"w").close()
    node_d = client.lookup(1 ,b"d")[1]
    node_f = client.lookup(node_d ,b"f")[1]
    key = mount.node_table.get(node_d).key
    mount.node_table.remove__key({key})
    return Fixture.all__logged("test_removed_0" ,[
      ("getattr ENOENT" ,client.getattr(node_d)[0] == errno.ENOENT)
      ,("lookup in it ENOENT" ,client.lookup(node_d ,b"f")[0] == errno.ENOENT)
      ,("create in it ENOENT" ,client.create(node_d ,b"g")[0] == errno.ENOENT)
      ,("node kept until forgotten" ,mount.node_table.get(node_d) is not None)
      ,("other nodes served" ,client.getattr(node_f)[0] == 0)
      ,("found again as a new node" ,client.lookup(1 ,b"d")[1] not in (None ,node_d))
    ])
  finally:
    place.close()

def test_statfs_0(io):
  place ,server ,mount ,client ,store = setup()
  try:
    error ,payload = client.call(P.STATFS ,1)
    s = os.statvfs(store)
    out = P.unpack("statfs_out" ,payload)
    return Fixture.all__logged("test_statfs_0" ,[
      ("answered" ,error == 0)
      ,("block size" ,out["bsize"] == s.f_bsize and out["frsize"] == s.f_frsize)
      ,("blocks" ,out["blocks"] == s.f_blocks)
    ])
  finally:
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
