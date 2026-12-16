#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_1

The hold, through a FUSE mount: a transfer is paused by the test after its
narrow hold; a worker of a stand-in that opens the item at its destination,
lists the destination directory, or renames a file into it, waits; one
working elsewhere in the same mount does not; status gives the transfer and
the number held; the mount cannot be ended meanwhile; after the transfer,
the waiting workers see the result, and none sees an error.

The mount, a temporary account and a stand-in under it come from the
Eanpi_Test gate; without it, or without /dev/fuse, the test fails, logging
why.
"""

import sys ,os ,time ,errno

import Mosaic
import Fixture
import Transfer


def test_hold_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_hold_0" ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    running = Fixture.ServerRunning(sandbox.place ,uid_admin=os.geteuid() ,fuse=sandbox.fuse)
    target ,store = running.mount("home" ,Fixture.owner() ,(U["uid"] ,U["gid"]))
    Fixture.tree__write(store ,{"a": None ,"a/item": b"item" ,"to": None ,"c": None ,"c/x": b"x"})
    as_u = sandbox.stand_in(U)
    hook ,reached ,go = Fixture.hook__pause("hold_narrow")
    request = Transfer.Request("H1" ,"move" ,target ,[b"a/item"] ,target ,b"to")
    thread ,box = Fixture.transfer__thread(running.server ,request ,hook)
    is__reached = reached.wait(10)
    t = target
    list_worker = [
      as_u.start("read" ,path=os.path.join(t ,"to" ,"item")).get("worker")
      ,as_u.start("listdir" ,path=os.path.join(t ,"to")).get("worker")
      ,as_u.start("rename" ,path=os.path.join(t ,"c" ,"x") ,path_new=os.path.join(t ,"to" ,"x")).get("worker")
    ]
    is__held = Fixture.wait__held(running.server ,3)
    time.sleep(0.3)
    is__waiting = all(as_u.poll(w).get("running") is True for w in list_worker)
    made_elsewhere = as_u.write(os.path.join(t ,"c" ,"new") ,b"new")
    listed_elsewhere = as_u.listdir(os.path.join(t ,"c"))
    is__still_waiting = all(as_u.poll(w).get("running") is True for w in list_worker)
    status = running.server.status()
    try:
      running.server.mount__end(target)
      error_unmount = 0
    except OSError as e:
      error_unmount = e.errno
    go.set()
    thread.join(20)
    list_answer = [as_u.wait(w ,20).get("answer") or {} for w in list_worker]
    result = box.get("result")
    return Fixture.all__logged("test_hold_0" ,[
      ("the transfer reached its narrow hold" ,is__reached)
      ,("three requests held" ,is__held)
      ,("the three workers wait" ,is__waiting and is__still_waiting)
      ,("status: the transfer and its held requests" ,status["transfer"] == {"id": "H1" ,"held": 3})
      ,("unmount refused while the transfer involves it" ,error_unmount == errno.EBUSY)
      ,("a worker elsewhere does not wait" ,made_elsewhere.get("ok") is True and "new" in listed_elsewhere.get("names" ,[]))
      ,("the transfer done" ,result is not None and result.outcome == "done")
      ,("opened the item at its destination" ,list_answer[0].get("data") == b"item")
      ,("listed the destination with the item" ,"item" in list_answer[1].get("names" ,[]))
      ,("renamed into the destination" ,list_answer[2].get("ok") is True and os.path.exists(os.path.join(store ,"to" ,"x")))
      ,("no worker saw an error" ,all(a.get("ok") is True for a in list_answer))
      ,("the hold ended" ,running.server.hold.count__held() == 0 and not running.server.hold.is__active())
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
