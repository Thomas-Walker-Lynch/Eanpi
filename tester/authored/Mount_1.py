#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_1

The hold, through a FUSE mount: a transfer is paused by the test after its
narrow hold; a child that opens the item at its destination, lists the
destination directory, or renames a file into it, waits; a child working
elsewhere in the same mount does not; status gives the transfer and the
number held; the mount cannot be ended meanwhile; after the transfer, the
waiting children see the result, and none sees an error.

Needs root and /dev/fuse; without them the test fails, logging why.
"""

import sys ,os ,time ,json ,errno

import Mosaic
import Fixture
import Transfer

INSIDE = (5000 ,5000)
U = Fixture.OUTSIDE_UID


def test_hold_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_hold_0" ,problem)
  place = Fixture.Place()
  running = Fixture.ServerRunning(place)
  list_child = []
  try:
    target ,store = running.mount("home" ,INSIDE ,(U ,U))
    Fixture.tree__write(store ,{"a": None ,"a/item": b"item" ,"to": None ,"c": None ,"c/x": b"x"} ,INSIDE)
    hook ,reached ,go = Fixture.hook__pause("hold_narrow")
    request = Transfer.Request("H1" ,"move" ,target ,[b"a/item"] ,target ,b"to")
    thread ,box = Fixture.transfer__thread(running.server ,request ,hook)
    is__reached = reached.wait(10)
    t = target
    open_item = Fixture.child__run(f"print(open({os.path.join(t ,'to' ,'item')!r}).read())" ,wait=False)
    list_to = Fixture.child__run(f"import os ,json; print(json.dumps(sorted(os.listdir({os.path.join(t ,'to')!r}))))" ,wait=False)
    rename_into = Fixture.child__run(f"import os; os.rename({os.path.join(t ,'c' ,'x')!r} ,{os.path.join(t ,'to' ,'x')!r}); print('renamed')" ,wait=False)
    list_child += [open_item ,list_to ,rename_into]
    is__held = Fixture.wait__held(running.server ,3)
    time.sleep(0.3)
    is__waiting = all(c.poll() is None for c in list_child)
    elsewhere = Fixture.child__run(
      f"import os; open({os.path.join(t ,'c' ,'new')!r} ,'w').write('new'); print(sorted(os.listdir({os.path.join(t ,'c')!r})))"
      ,timeout=10
    )
    is__still_waiting = all(c.poll() is None for c in list_child)
    status = running.server.status()
    try:
      running.server.mount__end(target)
      error_unmount = 0
    except OSError as e:
      error_unmount = e.errno
    go.set()
    thread.join(20)
    output = [c.communicate(timeout=20) for c in list_child]
    result = box.get("result")
    return Fixture.all__logged("test_hold_0" ,[
      ("the transfer reached its narrow hold" ,is__reached)
      ,("three requests held" ,is__held)
      ,("the three children wait" ,is__waiting and is__still_waiting)
      ,("status: the transfer and its held requests" ,status["transfer"] == {"id": "H1" ,"held": 3})
      ,("unmount refused while the transfer involves it" ,error_unmount == errno.EBUSY)
      ,("a child elsewhere does not wait" ,elsewhere.returncode == 0 and "new" in elsewhere.stdout)
      ,("the transfer done" ,result is not None and result.outcome == "done")
      ,("opened the item at its destination" ,output[0][0].strip() == "item")
      ,("listed the destination with the item" ,"item" in json.loads(output[1][0] or "[]"))
      ,("renamed into the destination" ,output[2][0].strip() == "renamed" and os.path.exists(os.path.join(store ,"to" ,"x")))
      ,("no child saw an error" ,all(c.returncode == 0 and err == "" for c ,(out ,err) in zip(list_child ,output)))
      ,("the hold ended" ,running.server.hold.count__held() == 0 and not running.server.hold.is__active())
    ])
  finally:
    for c in list_child:
      if c.poll() is None: c.kill()
    running.stop()
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
