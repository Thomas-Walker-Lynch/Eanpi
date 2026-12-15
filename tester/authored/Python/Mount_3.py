#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_3

Interrupt, through a FUSE mount: a child waiting on a held request and sent
SIGKILL ends at once, its request answered EINTR and taken off the queue;
and the transfer completes. A child sent a catchable signal sees an
interrupted call.

Needs root and /dev/fuse; without them the test fails, logging why.
"""

import sys ,os ,time ,signal

import Mosaic
import Fixture
import Transfer

INSIDE = (5000 ,5000)
U = Fixture.OUTSIDE_UID

CODE_HANDLED = """
import os ,signal ,errno
signal.signal(signal.SIGUSR1 ,lambda n ,f: None)
signal.siginterrupt(signal.SIGUSR1 ,True)
try:
  os.stat({path!r})
  print("answered")
except OSError as e:
  print(errno.errorcode[e.errno])
"""


def test_interrupt_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_interrupt_0" ,problem)
  place = Fixture.Place()
  running = Fixture.ServerRunning(place)
  list_child = []
  try:
    target ,store = running.mount("home" ,INSIDE ,(U ,U))
    Fixture.tree__write(store ,{"a": None ,"a/item": b"item" ,"to": None} ,INSIDE)
    hook ,reached ,go = Fixture.hook__pause("hold_narrow")
    thread ,box = Fixture.transfer__thread(running.server ,Transfer.Request("I1" ,"move" ,target ,[b"a/item"] ,target ,b"to") ,hook)
    is__reached = reached.wait(10)
    path = os.path.join(target ,"a" ,"item")
    killed = Fixture.child__run(f"import os; os.stat({path!r}); print('answered')" ,wait=False)
    handled = Fixture.child__run(CODE_HANDLED.format(path=path) ,wait=False)
    list_child += [killed ,handled]
    is__held = Fixture.wait__held(running.server ,2)
    start = time.time()
    killed.send_signal(signal.SIGKILL)
    killed.wait(10)
    took = time.time() - start
    handled.send_signal(signal.SIGUSR1)
    out_handled ,err_handled = handled.communicate(timeout=10)
    held_after = running.server.hold.count__held()
    go.set()
    thread.join(20)
    result = box.get("result")
    return Fixture.all__logged("test_interrupt_0" ,[
      ("paused" ,is__reached)
      ,("both held" ,is__held)
      ,("SIGKILL ends the child at once" ,killed.returncode == -signal.SIGKILL and took < 5)
      ,("a caught signal: an interrupted call" ,out_handled.strip() == "EINTR")
      ,("taken off the queue" ,held_after == 0)
      ,("the transfer completes" ,result is not None and result.outcome == "done" and os.path.exists(os.path.join(store ,"to" ,"item")))
    ])
  finally:
    for c in list_child:
      if c.poll() is None: c.kill()
    running.stop()
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
