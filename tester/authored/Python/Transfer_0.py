#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer_0

Copies and moves on temporary stores, through the server with ChannelRecord
mounts: within one file system, and between two (a tmpfs, under root); hard
links within the group kept; holes kept; times and user attributes kept;
replace, rename and merge; owners given; a failure before commit undone,
whether an OSError or a failure no check foresaw; a cancel; nodes of entries
that left a mount answering ENOENT; a file whose time is past the year 2262;
the sanity checks' warnings in the result, whether done or refused.

Under root the destination mount has an owner of its own, so the change of
owner is seen; under another account both owners are that account.
"""

import sys ,os ,stat ,errno ,subprocess

import Mosaic
import Fixture
import Protocol as P
import Server
import Transfer

OWNER_DESTINATION = (5101 ,5101)


def setup(dict_source ,dict_destination=None ,place=None):
  place = place or Fixture.Place()
  server = Server.Server()
  source ,_ ,ss = Fixture.mount__record(place ,"source" ,server)
  owner = OWNER_DESTINATION if os.geteuid() == 0 else None
  destination ,_ ,sd = Fixture.mount__record(place ,"destination" ,server ,owner_inside=owner ,outside=(1501 ,1501))
  Fixture.tree__write(ss ,dict_source)
  Fixture.tree__write(sd ,dict(dict_destination or {} ,to=None) ,owner)
  return place ,server ,source ,destination ,ss ,sd

def transfer(server ,source ,destination ,list_item ,operation="move" ,collision="refuse" ,merge="skip" ,path=b"to" ,id="T1" ,hook=None ,observe=None):
  request = Transfer.Request(id ,operation ,source.target ,list_item ,destination.target ,path ,collision ,merge)
  return server.transfer(request ,hook ,observe)

def is__clean(mount):
  """True when the storage's stage is empty and its record has no open transfer."""
  return Fixture.is__clean(mount)

def owner__all(root ,list_path):
  return {(os.lstat(os.path.join(root ,p)).st_uid ,os.lstat(os.path.join(root ,p)).st_gid) for p in list_path}

def owner_destination():
  return OWNER_DESTINATION if os.geteuid() == 0 else Fixture.owner()


def test_move_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({
    "a": None ,"a/x": None ,"a/x/f": b"f" ,"a/x/l": ("link" ,"f") ,"b": None ,"b/y": b"y" ,"c": None
  })
  try:
    os.utime(os.path.join(ss ,"a/x/f") ,ns=(1_000_000_123 ,2_000_000_456))
    os.chmod(os.path.join(ss ,"b/y") ,0o4751)
    ino = os.lstat(os.path.join(ss ,"a/x/f")).st_ino
    result = transfer(server ,source ,destination ,[b"a/x" ,b"b/y"])
    r = result.record()
    st_f = os.lstat(os.path.join(sd ,"to/x/f"))
    return Fixture.all__logged("test_move_0" ,[
      ("done" ,result.outcome == "done")
      ,("placed listed" ,[(p["source"] ,p["destination"]) for p in r["placed"]] == [("a/x" ,"to/x") ,("b/y" ,"to/y")])
      ,("at the destination" ,Fixture.tree__read(os.path.join(sd ,"to")) == {
        "x": ("directory" ,None ,0o755) ,"x/f": ("file" ,b"f" ,0o644) ,"x/l": ("link" ,"f" ,0) ,"y": ("file" ,b"y" ,0o751)
      })
      ,("gone from the source" ,sorted(os.listdir(ss)) == ["a" ,"b" ,"c"] and os.listdir(os.path.join(ss ,"a")) == [] and os.listdir(os.path.join(ss ,"b")) == [])
      ,("moved, not copied" ,st_f.st_ino == ino)
      ,("times kept" ,(st_f.st_atime_ns ,st_f.st_mtime_ns) == (1_000_000_123 ,2_000_000_456))
      ,("owner given" ,owner__all(sd ,["to/x" ,"to/x/f" ,"to/x/l" ,"to/y"]) == {owner_destination()})
      ,("setuid cleared and listed" ,r["bit"] == [{"path": "to/y" ,"bit": "setuid"}])
      ,("stage empty, no open transfer" ,is__clean(destination))
      ,("hold ended" ,not server.hold.is__active())
    ])
  finally:
    place.close()

def test_copy_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"one" ,"a/d": None ,"a/link": ("link" ,"/etc/hostname")})
  try:
    os.link(os.path.join(ss ,"a/f") ,os.path.join(ss ,"a/d/f2"))
    with open(os.path.join(ss ,"a/sparse") ,"wb") as f:
      f.seek(64 * 1024 * 1024)
      f.write(b"end")
    os.setxattr(os.path.join(ss ,"a/f") ,"user.note" ,b"kept")
    os.utime(os.path.join(ss ,"a/d") ,ns=(5_000_000_000 ,6_000_000_000))
    before = Fixture.tree__read(ss)
    result = transfer(server ,source ,destination ,[b"a"] ,operation="copy")
    st_f = os.lstat(os.path.join(sd ,"to/a/f"))
    st_f2 = os.lstat(os.path.join(sd ,"to/a/d/f2"))
    st_sparse = os.lstat(os.path.join(sd ,"to/a/sparse"))
    r = result.record()
    return Fixture.all__logged("test_copy_0" ,[
      ("done" ,result.outcome == "done")
      ,("source unchanged" ,Fixture.tree__read(ss) == before)
      ,("copy is the same" ,Fixture.tree__read(os.path.join(sd ,"to/a")) == Fixture.tree__read(os.path.join(ss ,"a")))
      ,("hard link kept" ,st_f.st_ino == st_f2.st_ino and st_f.st_nlink == 2)
      ,("a copy, not the source" ,st_f.st_ino != os.lstat(os.path.join(ss ,"a/f")).st_ino)
      ,("hole kept" ,st_sparse.st_size == 64 * 1024 * 1024 + 3 and st_sparse.st_blocks * 512 < 1024 * 1024)
      ,("user attribute kept" ,os.getxattr(os.path.join(sd ,"to/a/f") ,"user.note") == b"kept")
      ,("directory times kept" ,os.lstat(os.path.join(sd ,"to/a/d")).st_mtime_ns == 6_000_000_000)
      ,("owner given" ,owner__all(sd ,["to/a" ,"to/a/f" ,"to/a/d" ,"to/a/link" ,"to/a/sparse"]) == {owner_destination()})
      ,("absolute link reported" ,r["link"] == [{"path": "to/a/link" ,"text": "/etc/hostname" ,"why": "absolute"}])
      ,("stage empty, no open transfer" ,is__clean(destination))
    ])
  finally:
    place.close()

def test_replace_0(io):
  place ,server ,source ,destination ,ss ,sd = setup(
    {"a": None ,"a/d": None ,"a/d/f": b"new" ,"a/d/g": b"g"}
    ,{"to/d": None ,"to/d/f": b"old" ,"to/d/h": b"h"}
  )
  try:
    os.chmod(os.path.join(sd ,"to/d/f") ,0o600)
    os.chmod(os.path.join(sd ,"to/d") ,0o750)
    result = transfer(server ,source ,destination ,[b"a/d"] ,collision="replace")
    return Fixture.all__logged("test_replace_0" ,[
      ("done" ,result.outcome == "done")
      ,("replaced whole" ,Fixture.tree__read(os.path.join(sd ,"to")) == {
        "d": ("directory" ,None ,0o750) ,"d/f": ("file" ,b"new" ,0o600) ,"d/g": ("file" ,b"g" ,0o644)
      })
      ,("listed as replaced" ,result.record()["placed"] == [{"source": "a/d" ,"destination": "to/d" ,"replaced": True}])
      ,("stage empty, no open transfer" ,is__clean(destination))
    ])
  finally:
    place.close()

def test_rename_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f.txt": b"new" ,"b": None ,"b/f.txt": b"other"} ,{"to/f.txt": b"old"})
  try:
    result = transfer(server ,source ,destination ,[b"a/f.txt" ,b"b/f.txt"] ,operation="copy" ,collision="rename")
    return Fixture.all__logged("test_rename_0" ,[
      ("done" ,result.outcome == "done")
      ,("renamed" ,{k: v[1] for k ,v in Fixture.tree__read(os.path.join(sd ,"to")).items()} == {"f.txt": b"old" ,"f (1).txt": b"new" ,"f (2).txt": b"other"})
    ])
  finally:
    place.close()

def test_merge_0(io):
  place ,server ,source ,destination ,ss ,sd = setup(
    {"a": None ,"a/d": None ,"a/d/new": b"new" ,"a/d/both": b"source" ,"a/d/link": ("link" ,"t") ,"a/d/sub": None ,"a/d/sub/deep": b"deep"}
    ,{"to/d": None ,"to/d/both": b"destination" ,"to/d/link": ("link" ,"t") ,"to/d/sub": None}
  )
  try:
    result = transfer(server ,source ,destination ,[b"a/d"] ,collision="merge" ,merge="skip")
    return Fixture.all__logged("test_merge_0" ,[
      ("done" ,result.outcome == "done")
      ,("merged" ,{k: v[1] for k ,v in Fixture.tree__read(os.path.join(sd ,"to")).items()} == {
        "d": None ,"d/both": b"destination" ,"d/link": "t" ,"d/new": b"new" ,"d/sub": None ,"d/sub/deep": b"deep"
      })
      ,("skipped stays at the source" ,{k: v[1] for k ,v in Fixture.tree__read(ss).items()} == {"a": None ,"a/d": None ,"a/d/both": b"source"})
      ,("skipped listed" ,sorted(result.record()["skipped"]) == ["a/d/both" ,"a/d/link"])
    ])
  finally:
    place.close()

def test_same_mount_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"to": None})
  try:
    result = transfer(server ,source ,source ,[b"a/f"])
    return Fixture.all__logged("test_same_mount_0" ,[
      ("done" ,result.outcome == "done")
      ,("moved within the mount" ,{k: v[1] for k ,v in Fixture.tree__read(ss).items()} == {"a": None ,"to": None ,"to/f": b"f"})
      ,("stage empty, no open transfer" ,is__clean(source))
    ])
  finally:
    place.close()

def test_cross_filesystem_0(io):
  """The copy path of a move between two file systems: the planner is told
  the two stores do not share one, so the items are copied into the stage,
  cloned or copied region by region, and the source deleted after. The copy
  is real; only the planner's view of the file systems is given."""
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/d": None ,"a/d/f": b"f" ,"a/g": b"g"})
  try:
    os.link(os.path.join(ss ,"a/g") ,os.path.join(ss ,"a/d/g2"))
    with open(os.path.join(ss ,"a/sparse") ,"wb") as f:
      f.seek(8 * 1024 * 1024)
      f.write(b"end")
    expected = Fixture.tree__read(os.path.join(ss ,"a"))
    ino_before = os.lstat(os.path.join(ss ,"a/g")).st_ino
    result = transfer(server ,source ,destination ,[b"a"] ,observe=Fixture.observe__make(is__same_filesystem=False))
    st_sparse = os.lstat(os.path.join(sd ,"to/a/sparse"))
    return Fixture.all__logged("test_cross_filesystem_0" ,[
      ("done" ,result.outcome == "done")
      ,("not one file system" ,result.plan.is__same_filesystem is False)
      ,("at the destination" ,Fixture.tree__read(os.path.join(sd ,"to/a")) == expected)
      ,("copied, not renamed" ,os.lstat(os.path.join(sd ,"to/a/g")).st_ino != ino_before)
      ,("source deleted" ,os.listdir(ss) == [])
      ,("hard link kept" ,os.lstat(os.path.join(sd ,"to/a/g")).st_ino == os.lstat(os.path.join(sd ,"to/a/d/g2")).st_ino)
      ,("hole kept" ,st_sparse.st_blocks * 512 < 1024 * 1024)
      ,("stage empty, no open transfer" ,is__clean(destination))
    ])
  finally:
    place.close()

def test_failure_undone_0(io):
  list_result = []
  for operation in ("move" ,"copy"):
    place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"b": None ,"b/g": b"g"} ,{"to/old": b"old"})
    try:
      before_source ,before_destination = Fixture.tree__read(ss) ,Fixture.tree__read(sd)
      def hook(point):
        if point == "staged": raise OSError(errno.EIO ,"injected")
      result = transfer(server ,source ,destination ,[b"a/f" ,b"b/g"] ,operation=operation ,hook=hook)
      list_result += [
        (f"{operation}: error" ,result.outcome == "error" and result.error == "EIO")
        ,(f"{operation}: source as it was" ,Fixture.tree__read(ss) == before_source)
        ,(f"{operation}: destination as it was" ,Fixture.tree__read(sd) == before_destination)
        ,(f"{operation}: stage empty, no open transfer" ,is__clean(destination))
        ,(f"{operation}: hold ended" ,not server.hold.is__active())
      ]
    finally:
      place.close()
  return Fixture.all__logged("test_failure_undone_0" ,list_result)

def test_failure_unforeseen_0(io):
  """A failure that is not an OSError, such as a fault in the server's own
  code, still gives a result: error EIO, naming the exception, with its
  traceback for the log, and the transfer undone."""
  list_result = []
  for operation in ("move" ,"copy"):
    place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"b": None ,"b/g": b"g"} ,{"to/old": b"old"})
    try:
      before_source ,before_destination = Fixture.tree__read(ss) ,Fixture.tree__read(sd)
      def hook(point):
        if point == "staged": raise RuntimeError("injected")
      result = transfer(server ,source ,destination ,[b"a/f" ,b"b/g"] ,operation=operation ,hook=hook)
      list_result += [
        (f"{operation}: error EIO" ,result.outcome == "error" and result.error == "EIO")
        ,(f"{operation}: the message names the exception" ,"RuntimeError: injected" in result.message)
        ,(f"{operation}: a traceback for the log" ,"Traceback" in result.trace)
        ,(f"{operation}: the reply has no traceback" ,"trace" not in result.record())
        ,(f"{operation}: source as it was" ,Fixture.tree__read(ss) == before_source)
        ,(f"{operation}: destination as it was" ,Fixture.tree__read(sd) == before_destination)
        ,(f"{operation}: stage empty, no open transfer" ,is__clean(destination))
        ,(f"{operation}: hold ended" ,not server.hold.is__active())
        ,(f"{operation}: no transfer running" ,server.transfer_running is None)
      ]
    finally:
      place.close()
  return Fixture.all__logged("test_failure_unforeseen_0" ,list_result)

TIME_FAR = 12_000_000_000_000_000_000   # in the year 2350, past what a signed 64-bit count of nanoseconds holds

def test_time_far_0(io):
  """A file whose modification time is past the year 2262 is moved and
  copied, its time kept. Before pass 9 its time did not fit the record's
  integer, and the transfer ended with an exception."""
  list_result = []
  for operation in ("move" ,"copy"):
    place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f"})
    try:
      os.utime(os.path.join(ss ,"a/f") ,ns=(TIME_FAR ,TIME_FAR))
      os.utime(os.path.join(ss ,"a") ,ns=(TIME_FAR ,TIME_FAR))
      result = transfer(server ,source ,destination ,[b"a"] ,operation=operation)
      st_f = os.lstat(os.path.join(sd ,"to/a/f"))
      st_a = os.lstat(os.path.join(sd ,"to/a"))
      list_result += [
        (f"{operation}: done" ,result.outcome == "done")
        ,(f"{operation}: the file's time kept" ,st_f.st_mtime_ns == TIME_FAR)
        ,(f"{operation}: the directory's time kept" ,st_a.st_mtime_ns == TIME_FAR)
        ,(f"{operation}: stage empty, no open transfer" ,is__clean(destination))
      ]
    finally:
      place.close()
  return Fixture.all__logged("test_time_far_0" ,list_result)

def test_warning_0(io):
  """A transfer of a file whose time is damaged is made, and its result
  carries the warning; a refused one carries it too."""
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"b": None ,"b/g": b"g"} ,{"to/g": b"there"})
  try:
    os.utime(os.path.join(ss ,"a/f") ,ns=(TIME_FAR ,TIME_FAR))
    os.utime(os.path.join(ss ,"b/g") ,ns=(0 ,0))
    done = transfer(server ,source ,destination ,[b"a/f"]).record()
    refused = transfer(server ,source ,destination ,[b"b/g"] ,id="T2").record()
    return Fixture.all__logged("test_warning_0" ,[
      ("done" ,done["status"] == "done")
      ,("warned of the far time" ,[(w["reason"] ,w["entry"]) for w in done["warning"]] == [("time_future" ,"a/f")])
      ,("refused, by the collision" ,refused["status"] == "refused")
      ,("warned of the early time" ,[(w["reason"] ,w["entry"]) for w in refused["warning"]] == [("time_early" ,"b/g")])
    ])
  finally:
    place.close()

def test_cancel_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f"})
  try:
    before = Fixture.tree__read(ss)
    def hook(point):
      if point == "hold_narrow": server.cancel("T1")
    result = transfer(server ,source ,destination ,[b"a/f"] ,hook=hook)
    def hook_staging(point):
      if point == "planned": server.cancel("T2")
    result_staging = transfer(server ,source ,destination ,[b"a/f"] ,id="T2" ,hook=hook_staging)
    # a cancel after the item is placed, before the point of no return: the
    # placement is undone, and the item's owner and mode set back
    st_before = os.lstat(os.path.join(ss ,"a/f"))
    def hook_placed(point):
      if point == "place 0": server.cancel("T3")
    result_placed = transfer(server ,source ,destination ,[b"a/f"] ,id="T3" ,hook=hook_placed)
    st_after = os.lstat(os.path.join(ss ,"a/f"))
    return Fixture.all__logged("test_cancel_0" ,[
      ("cancelled" ,result.outcome == "cancelled" and result_staging.outcome == "cancelled")
      ,("cancelled after placing" ,result_placed.outcome == "cancelled")
      ,("nothing changed" ,Fixture.tree__read(ss) == before and os.listdir(os.path.join(sd ,"to")) == [])
      ,("the same file, its owner and mode as they were" ,(st_after.st_ino ,st_after.st_uid ,st_after.st_gid ,st_after.st_mode) == (st_before.st_ino ,st_before.st_uid ,st_before.st_gid ,st_before.st_mode))
      ,("stage empty, no open transfer" ,is__clean(destination))
    ])
  finally:
    place.close()

def test_refused_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f"} ,{"to/f": b"there"})
  try:
    before = Fixture.tree__read(ss) ,Fixture.tree__read(sd)
    result = transfer(server ,source ,destination ,[b"a/f"])
    r = result.record()
    return Fixture.all__logged("test_refused_0" ,[
      ("refused" ,result.outcome == "refused")
      ,("names the entry and reason" ,r["refusal"] == [{"reason": "collision" ,"entry": "to/f" ,"detail": "exists at the destination"}])
      ,("places nothing" ,(Fixture.tree__read(ss) ,Fixture.tree__read(sd)) == before and r["placed"] == [])
      ,("no open transfer" ,is__clean(destination))
      ,("no such mount" ,transfer(server ,source ,source ,[b"a/f"] ,path=b"to").outcome in ("done" ,"refused")
         and Transfer.run(server ,Transfer.Request("T9" ,"copy" ,b"/nowhere" ,[b"a"] ,destination.target ,b"to")).error == "ENOENT")
    ])
  finally:
    place.close()

def test_node_removed_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/d": None ,"a/d/f": b"f"} ,{"to/d": None ,"to/d/old": b"old"})
  try:
    client_s = Fixture.Client(server ,source ,source.channel)
    client_d = Fixture.Client(server ,destination ,destination.channel ,uid=1501 ,gid=1501)
    client_s.init()
    client_d.init()
    node_a = client_s.lookup(1 ,b"a")[1]
    node_d = client_s.lookup(node_a ,b"d")[1]
    node_to = client_d.lookup(1 ,b"to")[1]
    node_old_d = client_d.lookup(node_to ,b"d")[1]
    result = transfer(server ,source ,destination ,[b"a/d"] ,collision="replace")
    error_moved = client_s.getattr(node_d)[0]
    error_replaced = client_d.getattr(node_old_d)[0]
    error_new ,node_new ,attr_new = client_d.lookup(node_to ,b"d")
    return Fixture.all__logged("test_node_removed_0" ,[
      ("done" ,result.outcome == "done")
      ,("moved away: ENOENT in the source mount" ,error_moved == errno.ENOENT)
      ,("replaced: ENOENT in the destination mount" ,error_replaced == errno.ENOENT)
      ,("the parent still served" ,client_s.getattr(node_a)[0] == 0)
      ,("found at the destination" ,error_new == 0 and node_new != node_old_d and attr_new["uid"] == 1501)
    ])
  finally:
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
