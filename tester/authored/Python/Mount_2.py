#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_2

Attached, through a FUSE mount: a stand-in holding an item open, or memory
mapped with its descriptor closed, makes the transfer refused as attached,
naming the entry, and the thread and uid that opened it; the stand-in sees
nothing, and goes on reading its file. Once it is done and the kernel has
released the file, the same transfer is made.

The mount, a temporary account and a stand-in under it come from the
Eanpi_Test gate; without it, or without /dev/fuse, each test fails, logging
why.
"""

import sys ,os ,time

import Mosaic
import Fixture
import Transfer


def attached__case(test_name ,is__map):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run(test_name ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    running = Fixture.ServerRunning(sandbox.place ,uid_admin=os.geteuid() ,fuse=sandbox.fuse)
    target ,store = running.mount("home" ,Fixture.owner() ,(U["uid"] ,U["gid"]))
    Fixture.tree__write(store ,{"a": None ,"a/item": b"item content" ,"to": None})
    as_u = sandbox.stand_in(U)
    held = as_u.hold(os.path.join(target ,"a" ,"item") ,is__map)
    request = Transfer.Request("A1" ,"move" ,target ,[b"a/item"] ,target ,b"to")
    result = running.server.transfer(request)
    record = result.record()
    is__unmoved = os.path.exists(os.path.join(store ,"a" ,"item")) and os.listdir(os.path.join(store ,"to")) == []
    released = as_u.release(held.get("hold"))
    deadline = time.time() + 10
    while time.time() < deadline and running.server.mount__find(target).handle_table.list__handle():
      time.sleep(0.05)
    result_after = running.server.transfer(Transfer.Request("A2" ,"move" ,target ,[b"a/item"] ,target ,b"to"))
    refusal = record.get("refusal" ,[])
    return Fixture.all__logged(test_name ,[
      ("held" ,held.get("ok") is True)
      ,("refused" ,result.outcome == "refused")
      ,("as attached, naming the item" ,[(r["reason"] ,r["entry"]) for r in refusal] == [("attached" ,"a/item")])
      ,("naming the process and uid" ,bool(refusal) and f"uid {U['uid']}" in refusal[0]["detail"] and ", pid " in refusal[0]["detail"])
      ,("nothing moved" ,is__unmoved)
      ,("the stand-in saw nothing" ,released.get("data") == b"item content")
      ,("made once released" ,result_after.outcome == "done" and os.path.exists(os.path.join(store ,"to" ,"item")))
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()

def test_open_0(io):
  return attached__case("test_open_0" ,False)

def test_map_0(io):
  return attached__case("test_map_0" ,True)


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
