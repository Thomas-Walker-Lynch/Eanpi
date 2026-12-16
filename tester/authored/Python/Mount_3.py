#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_3

Interrupt, through a FUSE mount: a stand-in's worker waiting on a held
request and sent SIGKILL ends at once, its request answered EINTR and taken
off the queue; and the transfer completes. A worker that catches the signal
sent sees an interrupted call.

The mount, a temporary account and a stand-in under it come from the
Eanpi_Test gate; the stand-in signals its own workers. Without the gate, or
without /dev/fuse, the test fails, logging why.
"""

import sys ,os ,time

import Mosaic
import Fixture
import Transfer


def test_interrupt_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_interrupt_0" ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    running = Fixture.ServerRunning(sandbox.place ,uid_admin=os.geteuid() ,fuse=sandbox.fuse)
    target ,store = running.mount("home" ,Fixture.owner() ,(U["uid"] ,U["gid"]))
    Fixture.tree__write(store ,{"a": None ,"a/item": b"item" ,"to": None})
    as_u = sandbox.stand_in(U)
    hook ,reached ,go = Fixture.hook__pause("hold_narrow")
    thread ,box = Fixture.transfer__thread(running.server ,Transfer.Request("I1" ,"move" ,target ,[b"a/item"] ,target ,b"to") ,hook)
    is__reached = reached.wait(10)
    path = os.path.join(target ,"a" ,"item")
    killed = as_u.start("stat" ,path=path).get("worker")
    handled = as_u.start("stat" ,is__handler=True ,path=path).get("worker")
    is__held = Fixture.wait__held(running.server ,2)
    start = time.time()
    as_u.signal(killed ,"SIGKILL")
    end_killed = as_u.wait(killed ,10)
    took = time.time() - start
    as_u.signal(handled ,"SIGUSR1")
    end_handled = as_u.wait(handled ,10)
    held_after = running.server.hold.count__held()
    go.set()
    thread.join(20)
    result = box.get("result")
    return Fixture.all__logged("test_interrupt_0" ,[
      ("paused" ,is__reached)
      ,("both held" ,is__held)
      ,("SIGKILL ends the worker at once" ,end_killed.get("signal") == "SIGKILL" and took < 5)
      ,("a caught signal: an interrupted call" ,Fixture.answer__errno(end_handled.get("answer") or {}) == "EINTR")
      ,("taken off the queue" ,held_after == 0)
      ,("the transfer completes" ,result is not None and result.outcome == "done" and os.path.exists(os.path.join(store ,"to" ,"item")))
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
