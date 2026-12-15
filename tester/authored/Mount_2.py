#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_2

Attached, through a FUSE mount: a child holding an item open, or memory
mapped with its descriptor closed, makes the transfer refused as attached,
naming the entry, and the thread and uid that opened it; the child sees
nothing, and goes on reading its file. Once the child is done and the
kernel has released the file, the same transfer is made.

Needs root and /dev/fuse; without them each test fails, logging why.
"""

import sys ,os ,time

import Mosaic
import Fixture
import Transfer

INSIDE = (5000 ,5000)
U = Fixture.OUTSIDE_UID

CODE_OPEN = """
import sys
f = open({path!r})
print("ready" ,flush=True)
sys.stdin.read()
print(f.read())
"""

CODE_MAP = """
import sys ,os ,mmap
fd = os.open({path!r} ,os.O_RDONLY)
m = mmap.mmap(fd ,0 ,prot=mmap.PROT_READ)
os.close(fd)
print("ready" ,flush=True)
sys.stdin.read()
print(m[:].decode())
"""


def attached__case(test_name ,code):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run(test_name ,problem)
  place = Fixture.Place()
  running = Fixture.ServerRunning(place)
  child = None
  try:
    target ,store = running.mount("home" ,INSIDE ,(U ,U))
    Fixture.tree__write(store ,{"a": None ,"a/item": b"item content" ,"to": None} ,INSIDE)
    child = Fixture.child__run(code.format(path=os.path.join(target ,"a" ,"item")) ,wait=False ,is__stdin=True)
    is__ready = child.stdout.readline().strip() == "ready"
    request = Transfer.Request("A1" ,"move" ,target ,[b"a/item"] ,target ,b"to")
    result = running.server.transfer(request)
    record = result.record()
    is__unmoved = os.path.exists(os.path.join(store ,"a" ,"item")) and os.listdir(os.path.join(store ,"to")) == []
    out ,err = child.communicate("" ,timeout=20)
    deadline = time.time() + 10
    while time.time() < deadline and running.server.mount__find(target).handle_table.list__handle():
      time.sleep(0.05)
    result_after = running.server.transfer(Transfer.Request("A2" ,"move" ,target ,[b"a/item"] ,target ,b"to"))
    refusal = record.get("refusal" ,[])
    return Fixture.all__logged(test_name ,[
      ("child ready" ,is__ready)
      ,("refused" ,result.outcome == "refused")
      ,("as attached, naming the item" ,[(r["reason"] ,r["entry"]) for r in refusal] == [("attached" ,"a/item")])
      ,("naming the uid" ,bool(refusal) and f"uid {U}" in refusal[0]["detail"] and "thread" in refusal[0]["detail"])
      ,("nothing moved" ,is__unmoved)
      ,("the child saw nothing" ,child.returncode == 0 and out.strip() == "item content" and err == "")
      ,("made once released" ,result_after.outcome == "done" and os.path.exists(os.path.join(store ,"to" ,"item")))
    ])
  finally:
    if child is not None and child.poll() is None: child.kill()
    running.stop()
    place.close()

def test_open_0(io):
  return attached__case("test_open_0" ,CODE_OPEN)

def test_map_0(io):
  return attached__case("test_map_0" ,CODE_MAP)


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
