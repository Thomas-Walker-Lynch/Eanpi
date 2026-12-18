#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Plan_0

Deciding what a transfer will do: the closure and the hold set; the
refusals of Check that need no root (attached, not_found, link_outside,
special_file, collision, into_itself); each collision option; the rename
numbering; the permission rules; items dropped; links reported.
Transfer·Plan_1 has the refusals that need root.
"""

import sys ,os ,stat

import Mosaic
import Fixture
import Protocol as P
import Server
import Transfer

Plan = Fixture.module("Transfer·Plan")


def setup(dict_source ,dict_destination=None):
  """Two mounts on one file system: source with dict_source, destination
  with dict_destination and a directory 'to'."""
  place = Fixture.Place()
  server = Server.Server()
  source ,channel_source ,store_source = Fixture.mount__record(place ,"source" ,server)
  destination ,channel_destination ,store_destination = Fixture.mount__record(place ,"destination" ,server)
  Fixture.tree__write(store_source ,dict_source)
  Fixture.tree__write(store_destination ,dict(dict_destination or {} ,to=None))
  return place ,server ,source ,destination ,store_source ,store_destination

def plan__make(source ,destination ,list_item ,collision="refuse" ,merge="skip" ,operation="move" ,path=b"to" ,attached=None ,observe=None):
  request = Plan.Request("t1" ,operation ,source.target ,list_item ,destination.target ,path ,collision ,merge)
  return Plan.make(source ,destination ,request ,attached or {} ,observe)

def list__reason(plan):
  return sorted((r.reason ,os.fsdecode(r.entry)) for r in plan.list_refusal)

def list__placement(plan):
  return [(os.fsdecode(p.source) ,os.fsdecode(p.destination) ,p.is__replace) for p in plan.list_placement]

def key__of(path):
  st = os.lstat(path)
  return (st.st_dev ,st.st_ino)


def test_closure_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/x": None ,"a/x/f": b"f" ,"b": None ,"b/y": b"y" ,"c": None})
  try:
    plan = plan__make(source ,destination ,[b"a/x" ,b"b/y"])
    path_source = sorted(os.fsdecode(p) for p ,k in plan.list_entry_source)
    hold = plan.set_key_hold
    return Fixture.all__logged("test_closure_0" ,[
      ("not refused" ,plan.list_refusal == [])
      ,("closure" ,path_source == ["a/x" ,"a/x/f" ,"b/y"])
      ,("placements" ,list__placement(plan) == [("a/x" ,"to/x" ,False) ,("b/y" ,"to/y" ,False)])
      ,("hold: the items" ,key__of(os.path.join(ss ,"a/x/f")) in hold and key__of(os.path.join(ss ,"b/y")) in hold)
      ,("hold: the directories they come from" ,key__of(os.path.join(ss ,"a")) in hold and key__of(os.path.join(ss ,"b")) in hold)
      ,("hold: the destination" ,key__of(os.path.join(sd ,"to")) in hold)
      ,("hold: not elsewhere" ,key__of(os.path.join(ss ,"c")) not in hold)
      ,("same file system" ,plan.is__same_filesystem is True)
      ,("journal record round trip" ,Plan.Plan.from_record(plan.record()).record() == plan.record())
    ])
  finally:
    place.close()

def test_refusal_0(io):
  place ,server ,source ,destination ,ss ,sd = setup(
    {"a": None ,"a/f": b"f" ,"a/pipe": ("fifo" ,) ,"b": None ,"b/f": b"other f" ,"c": None ,"c/h": b"h" ,"keep": None}
    ,{"to/exists": b"there"}
  )
  try:
    os.link(os.path.join(ss ,"c/h") ,os.path.join(ss ,"keep/h2"))
    plan_special = plan__make(source ,destination ,[b"a"])
    plan_found = plan__make(source ,destination ,[b"none" ,b"a/f"])
    plan_found_destination = plan__make(source ,destination ,[b"a/f"] ,path=b"nowhere")
    plan_link = plan__make(source ,destination ,[b"c"])
    plan_link_kept = plan__make(source ,destination ,[b"c" ,b"keep"])
    plan_two_name = plan__make(source ,destination ,[b"a/f" ,b"b/f"])
    plan_two_name_rename = plan__make(source ,destination ,[b"a/f" ,b"b/f"] ,collision="rename")
    os.mkdir(os.path.join(sd ,"to" ,"exists_dir"))
    with open(os.path.join(ss ,"c" ,"exists") ,"w") as f: f.write("x")
    plan_exists = plan__make(source ,destination ,[b"c/exists"])
    plan_into = plan__make(source ,source ,[b"a"] ,path=b"a")
    return Fixture.all__logged("test_refusal_0" ,[
      ("special_file" ,list__reason(plan_special) == [("special_file" ,"a/pipe")])
      ,("special file places nothing" ,plan_special.list_placement == [])
      ,("not_found item" ,list__reason(plan_found) == [("not_found" ,"none")])
      ,("not_found destination" ,list__reason(plan_found_destination) == [("not_found" ,"nowhere")])
      ,("link_outside" ,list__reason(plan_link) == [("link_outside" ,"c/h")])
      ,("hard links within the group" ,list__reason(plan_link_kept) == [])
      ,("two items of one name" ,list__reason(plan_two_name) == [("collision" ,"a/f") ,("collision" ,"b/f")])
      ,("two items of one name, rename" ,list__placement(plan_two_name_rename) == [("a/f" ,"to/f" ,False) ,("b/f" ,"to/f (1)" ,False)])
      ,("collision at the destination" ,list__reason(plan_exists) == [("collision" ,"to/exists")])
      ,("into itself" ,("into_itself" ,"a") in list__reason(plan_into))
    ])
  finally:
    place.close()

def test_attached_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f"} ,{"to/f": b"old"})
  try:
    client = Fixture.Client(server ,source ,source.channel)
    client.init()
    node_a = client.lookup(1 ,b"a")[1]
    node_f = client.lookup(node_a ,b"f")[1]
    fh = client.open(node_f)[1]
    attached = Transfer.attached__snapshot([source ,destination])
    plan = plan__make(source ,destination ,[b"a/f"] ,collision="replace" ,attached=attached)
    client.release(node_f ,fh)
    plan_released = plan__make(source ,destination ,[b"a/f"] ,collision="replace" ,attached=Transfer.attached__snapshot([source ,destination]))
    client_d = Fixture.Client(server ,destination ,destination.channel)
    client_d.init()
    node_to = client_d.lookup(1 ,b"to")[1]
    node_old = client_d.lookup(node_to ,b"f")[1]
    fh_old = client_d.open(node_old)[1]
    plan_destination = plan__make(source ,destination ,[b"a/f"] ,collision="replace" ,attached=Transfer.attached__snapshot([source ,destination]))
    detail = plan.list_refusal[0].detail if plan.list_refusal else ""
    return Fixture.all__logged("test_attached_0" ,[
      ("attached at the source" ,list__reason(plan) == [("attached" ,"a/f")])
      ,("names the thread and uid" ,"thread 4242" in detail and f"uid {Fixture.OUTSIDE_UID}" in detail)
      ,("released, not attached" ,list__reason(plan_released) == [])
      ,("attached at the destination" ,list__reason(plan_destination) == [("attached" ,"to/f")])
    ])
  finally:
    place.close()

def test_process_text_0(io):
  """
  process__text against a /proc made in a temporary directory: a thread of
  another name than its program, the main thread, and a thread whose
  process has ended.
  """
  import tempfile
  with tempfile.TemporaryDirectory() as dirpa:
    def proc(tid ,tgid ,comm):
      os.mkdir(os.path.join(dirpa ,str(tid)))
      with open(os.path.join(dirpa ,str(tid) ,"status") ,"w") as f: f.write(f"Name:\t{comm}\nTgid:\t{tgid}\nPid:\t{tid}\n")
      with open(os.path.join(dirpa ,str(tid) ,"comm") ,"w") as f: f.write(comm + "\n")
    proc(4321 ,4321 ,"nautilus")
    proc(4325 ,4321 ,"pool-spawner")
    proc(4326 ,4321 ,"nautilus")
    uid = Fixture.OUTSIDE_UID
    text_thread = Plan.process__text(4325 ,uid ,dirpa)
    text_main = Plan.process__text(4321 ,uid ,dirpa)
    text_same_name = Plan.process__text(4326 ,uid ,dirpa)
    text_ended = Plan.process__text(9999 ,uid ,dirpa)
    root = Plan.process__text(4321 ,0 ,dirpa)
  return Fixture.all__logged("test_process_text_0" ,[
    ("a thread of another name" ,text_thread == f"nautilus, pid 4321, thread 4325 (pool-spawner), under uid {uid}")
    ,("the main thread" ,text_main == f"nautilus, pid 4321, under uid {uid}")
    ,("a thread of the program's name" ,text_same_name == f"nautilus, pid 4321, thread 4326, under uid {uid}")
    ,("ended" ,text_ended == f"a process now ended, thread 9999, under uid {uid}")
    ,("an account by name" ,root.endswith("under root (uid 0)"))
  ])

def test_rename_numbering_0(io):
  place ,server ,source ,destination ,ss ,sd = setup(
    {"a": None ,"a/report.txt": b"r" ,"a/.bashrc": b"b" ,"a/archive.tar.gz": b"z" ,"a/plain": b"p"}
    ,{"to/report.txt": b"" ,"to/report (1).txt": b"" ,"to/.bashrc": b"" ,"to/archive.tar.gz": b"" ,"to/plain": b""}
  )
  try:
    plan = plan__make(source ,destination ,[b"a/report.txt" ,b"a/.bashrc" ,b"a/archive.tar.gz" ,b"a/plain"] ,collision="rename")
    return Fixture.all__logged("test_rename_numbering_0" ,[
      ("numbers" ,[d for s ,d ,r in list__placement(plan)] == ["to/report (2).txt" ,"to/.bashrc (1)" ,"to/archive.tar (1).gz" ,"to/plain (1)"])
      ,("split" ,Plan.name__split_extension(b".bashrc") == (b".bashrc" ,b"") and Plan.name__split_extension(b"a.b.c") == (b"a.b" ,b".c"))
    ])
  finally:
    place.close()

def test_replace_permission_0(io):
  place ,server ,source ,destination ,ss ,sd = setup(
    {"a": None ,"a/d": None ,"a/d/f": b"new" ,"a/d/g": b"new g" ,"a/d/s": b"setuid" ,"a/d/sub": None}
    ,{"to/d": None ,"to/d/f": b"old" ,"to/d/sub": b"a file where the item has a directory"}
  )
  try:
    os.chmod(os.path.join(ss ,"a/d") ,0o755)
    os.chmod(os.path.join(ss ,"a/d/f") ,0o644)
    os.chmod(os.path.join(ss ,"a/d/g") ,0o604)
    os.chmod(os.path.join(ss ,"a/d/s") ,0o6755)
    os.chmod(os.path.join(ss ,"a/d/sub") ,0o2755)
    os.chmod(os.path.join(sd ,"to/d") ,0o700)
    os.chmod(os.path.join(sd ,"to/d/f") ,0o600)
    plan = plan__make(source ,destination ,[b"a/d"] ,collision="replace")
    p = plan.list_placement[0] if plan.list_placement else None
    mode = p.dict_mode if p else {}
    return Fixture.all__logged("test_replace_permission_0" ,[
      ("one replacing placement" ,list__placement(plan) == [("a/d" ,"to/d" ,True)])
      ,("replaced key" ,p is not None and p.key_replaced == key__of(os.path.join(sd ,"to/d")))
      ,("the directory takes the replaced one's bits" ,mode.get(b"") == 0o700)
      ,("a file takes the replaced file's bits" ,mode.get(b"f") == 0o600)
      ,("a new entry keeps its own" ,mode.get(b"g") == 0o604)
      ,("not of its own kind: its own" ,mode.get(b"sub") == 0o2755)
      ,("setuid and setgid cleared on a file" ,mode.get(b"s") == 0o755)
      ,("bits listed" ,sorted(plan.list_bit) == [(b"to/d/s" ,"setgid") ,(b"to/d/s" ,"setuid")])
      ,("replaced tree in the closure" ,sorted(os.fsdecode(x) for x ,k in plan.list_entry_destination) == ["to/d" ,"to/d/f" ,"to/d/sub"])
    ])
  finally:
    place.close()

def test_merge_0(io):
  dict_source = {
    "a": None ,"a/d": None ,"a/d/new": b"n" ,"a/d/both": b"source" ,"a/d/old": b"source old" ,"a/d/link": ("link" ,"t")
    ,"a/d/sub": None ,"a/d/sub/deep": b"deep" ,"a/d/kind": None
  }
  dict_destination = {
    "to/d": None ,"to/d/both": b"destination" ,"to/d/old": b"destination newer" ,"to/d/link": ("link" ,"t")
    ,"to/d/sub": None ,"to/d/kind": b"a file"
  }
  place ,server ,source ,destination ,ss ,sd = setup(dict_source ,dict_destination)
  try:
    os.utime(os.path.join(ss ,"a/d/old") ,(1000 ,1000))
    os.utime(os.path.join(sd ,"to/d/old") ,(2000 ,2000))
    os.utime(os.path.join(ss ,"a/d/both") ,(3000 ,3000))
    os.utime(os.path.join(sd ,"to/d/both") ,(2000 ,2000))
    result = {}
    for choice in ("skip" ,"clobber" ,"update" ,"rename"):
      plan = plan__make(source ,destination ,[b"a/d"] ,collision="merge" ,merge=choice)
      result[choice] = (list__placement(plan) ,sorted(os.fsdecode(p) for p in plan.list_skipped) ,[os.fsdecode(p) for p in plan.list_same] ,[os.fsdecode(p) for p in plan.list_directory_merged])
    common = [("a/d/new" ,"to/d/new" ,False) ,("a/d/sub/deep" ,"to/d/sub/deep" ,False)]
    def placed(choice): return sorted(result[choice][0])
    return Fixture.all__logged("test_merge_0" ,[
      ("skip" ,placed("skip") == sorted(common) and result["skip"][1] == ["a/d/both" ,"a/d/kind" ,"a/d/old"])
      ,("clobber" ,placed("clobber") == sorted(common + [("a/d/both" ,"to/d/both" ,True) ,("a/d/kind" ,"to/d/kind" ,True) ,("a/d/old" ,"to/d/old" ,True)]))
      ,("update" ,placed("update") == sorted(common + [("a/d/both" ,"to/d/both" ,True)]) and result["update"][1] == ["a/d/kind" ,"a/d/old"])
      ,("rename" ,placed("rename") == sorted(common + [("a/d/both" ,"to/d/both (1)" ,False) ,("a/d/kind" ,"to/d/kind (1)" ,False) ,("a/d/old" ,"to/d/old (1)" ,False)]))
      ,("same links" ,result["skip"][2] == ["a/d/link"])
      ,("directories merged" ,result["skip"][3] == ["a/d" ,"a/d/sub"])
    ])
  finally:
    place.close()

def test_dropped_and_link_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({
    "a": None ,"a/f": b"f" ,"a/abs": ("link" ,"/etc/passwd") ,"a/in": ("link" ,"f") ,"a/out": ("link" ,"../b/g")
    ,"a/up": ("link" ,"../../x") ,"b": None ,"b/g": b"g"
  })
  try:
    plan = plan__make(source ,destination ,[b"a" ,b"a/f" ,b"a" ,b"b"])
    plan_alone = plan__make(source ,destination ,[b"a"])
    return Fixture.all__logged("test_dropped_and_link_0" ,[
      ("below another item, and twice, dropped" ,[os.fsdecode(p) for p in plan.list_dropped] == ["a/f" ,"a"])
      ,("placements" ,list__placement(plan) == [("a" ,"to/a" ,False) ,("b" ,"to/b" ,False)])
      ,("links with b in the group" ,sorted((os.fsdecode(p) ,w) for p ,t ,w in plan.list_link) == [("to/a/abs" ,"absolute") ,("to/a/up" ,"outside")])
      ,("links with a alone" ,sorted((os.fsdecode(p) ,w) for p ,t ,w in plan_alone.list_link) == [("to/a/abs" ,"absolute") ,("to/a/out" ,"outside") ,("to/a/up" ,"outside")])
    ])
  finally:
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
