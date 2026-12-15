#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Recovery_0

A transfer stopped after each record of its journal, by a crash the test
injects (Transfer·Recovery.Crash, raised by the hook: no undo, as a power
cut), is recovered when its mounts are made again by a new server: undone
before commit, finished after it. The stores end as before the transfer or
as after it, never between, and the stage and journal end empty.
"""

import sys ,os ,subprocess

import Mosaic
import Fixture
import Server
import Transfer

Test = Fixture.module("Transfer_0")
Recovery = Fixture.module("Transfer·Recovery")

POINT = ("plan" ,"staged" ,"commit" ,"placed" ,"done")
SOURCE = {"a": None ,"a/f": b"free" ,"a/s": None ,"a/s/t": b"t" ,"b": None ,"b/d": None ,"b/d/n": b"new"}
DESTINATION = {"to/d": None ,"to/d/o": b"old"}
ITEM = [b"a/f" ,b"a/s" ,b"b/d"]


def state(place):
  return Fixture.tree__read(place.path("data" ,"source")) ,Fixture.tree__read(place.path("data" ,"destination"))

def state__expected(operation):
  """(before ,after) of a transfer made without a crash."""
  place ,server ,source ,destination ,ss ,sd = Test.setup(SOURCE ,DESTINATION)
  try:
    before = state(place)
    result = Test.transfer(server ,source ,destination ,ITEM ,operation=operation ,collision="replace")
    if result.outcome != "done": raise RuntimeError(f"the transfer without a crash: {result.outcome}")
    return before ,state(place)
  finally:
    place.close()

def mount__again(place ,server ,name):
  owner = Test.OWNER_DESTINATION if name == "destination" and os.geteuid() == 0 else None
  outside = (1501 ,1501) if name == "destination" else None
  return Fixture.mount__record(place ,name ,server ,owner_inside=owner ,outside=outside ,is__existing=True)[0]

def crash__recover(operation ,point ,order=("source" ,"destination") ,damage=None):
  """Crashes a transfer at point, recovers it with a new server mounting
  the stores in order. Returns (state ,is__clean ,recoveries still waiting)."""
  place ,server ,source ,destination ,ss ,sd = Test.setup(SOURCE ,DESTINATION)
  try:
    def hook(at):
      if at == point: raise Recovery.Crash(at)
    try:
      Test.transfer(server ,source ,destination ,ITEM ,operation=operation ,collision="replace" ,hook=hook)
      return None ,False ,["no crash"]
    except Recovery.Crash:
      pass
    for mount in list(server.list_mount): mount.close()
    if damage is not None: damage(place)
    server_again = Server.Server()
    for name in order:
      mount__again(place ,server_again ,name)
    destination_again = server_again.mount__find_store(sd)
    return state(place) ,Test.is__clean(destination_again) ,list(server_again.list_recovery_pending)
  finally:
    place.close()


def test_move_0(io):
  before ,after = state__expected("move")
  list_condition = []
  for point in POINT:
    got ,is__clean ,pending = crash__recover("move" ,point)
    expected = before if point in ("plan" ,"staged") else after
    list_condition += [(f"move, crash after {point}: {'undone' if expected is before else 'finished'}" ,got == expected) ,(f"move, {point}: clean" ,is__clean) ,(f"move, {point}: none waiting" ,pending == [])]
  return Fixture.all__logged("test_move_0" ,list_condition)

def test_copy_0(io):
  before ,after = state__expected("copy")
  list_condition = []
  for point in POINT:
    got ,is__clean ,pending = crash__recover("copy" ,point)
    expected = before if point in ("plan" ,"staged") else after
    list_condition += [(f"copy, crash after {point}: {'undone' if expected is before else 'finished'}" ,got == expected) ,(f"copy, {point}: clean" ,is__clean)]
  return Fixture.all__logged("test_copy_0" ,list_condition)

def test_order_0(io):
  """The destination mounted first: its recovery waits for the source's store."""
  before ,after = state__expected("move")
  got_before ,clean_before ,_ = crash__recover("move" ,"staged" ,order=("destination" ,"source"))
  got_after ,clean_after ,_ = crash__recover("move" ,"commit" ,order=("destination" ,"source"))
  return Fixture.all__logged("test_order_0" ,[
    ("undone once the source is mounted" ,got_before == before and clean_before)
    ,("finished once the source is mounted" ,got_after == after and clean_after)
  ])

def test_cut_record_0(io):
  """A last record cut short by the crash is passed over."""
  before ,after = state__expected("move")
  def cut(place):
    journal = place.path("data" ,"work_destination" ,"journal" ,"T1")
    with open(journal ,"ab") as f: f.write(b'{"record": "comm')
  got ,is__clean ,_ = crash__recover("move" ,"staged" ,damage=cut)
  return Fixture.all__logged("test_cut_record_0" ,[
    ("undone" ,got == before)
    ,("clean" ,is__clean)
  ])


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
