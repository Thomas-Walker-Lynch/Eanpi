#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Plan_2

The check permission: what each side's account could not have done itself
is refused, the source read with the source account's rights, and the
destination written with the destination account's. The modes and owners
are given to the planner through its Observe, so these tests run under any
account, and the walk itself still reaches every entry.
"""

import sys ,os

import Mosaic
import Fixture
import Server

Test = Fixture.module("Transfer·Plan_0")

OTHER = 4321
# Root may do everything, so the stores are given an ordinary owner when the
# tests run under root; under another account they are that account's.
OWNER = (1234 ,1234) if os.geteuid() == 0 else Fixture.owner()


def setup(dict_source ,dict_destination=None):
  """Two mounts on one file system, owned by OWNER: source with dict_source,
  destination with dict_destination and a directory 'to'."""
  place = Fixture.Place()
  server = Server.Server()
  source ,_ ,ss = Fixture.mount__record(place ,"source" ,server ,owner_inside=OWNER)
  destination ,_ ,sd = Fixture.mount__record(place ,"destination" ,server ,owner_inside=OWNER)
  Fixture.tree__write(ss ,dict_source ,OWNER if OWNER != Fixture.owner() else None)
  Fixture.tree__write(sd ,dict(dict_destination or {} ,to=None) ,OWNER if OWNER != Fixture.owner() else None)
  return place ,server ,source ,destination ,ss ,sd


def permission__list(plan):
  return [e for r ,e in Test.list__reason(plan) if r == "permission"]


def test_allowed_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"a/x": None ,"a/x/g": b"g"} ,{"to/a": None})
  try:
    plan_move = Test.plan__make(source ,destination ,[b"a"])
    plan_replace = Test.plan__make(source ,destination ,[b"a"] ,collision="replace")
    return Fixture.all__logged("test_allowed_0" ,[
      ("a move with ordinary modes" ,permission__list(Test.plan__make(source ,destination ,[b"a"] ,collision="rename")) == [])
      ,("a replace with ordinary modes" ,permission__list(plan_replace) == [])
      ,("refuse names only the collision" ,Test.list__reason(plan_move) == [("collision" ,"to/a")])
    ])
  finally:
    place.close()

def test_source_read_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"a/x": None ,"a/x/g": b"g"})
  try:
    file_closed = Fixture.observe__make(stat={"a/f": {"st_mode": 0o100200}})
    directory_closed = Fixture.observe__make(stat={"a/x": {"st_mode": 0o040300}})
    other_closed = Fixture.observe__make(stat={"a/f": {"st_mode": 0o100604 ,"st_gid": OTHER}})
    return Fixture.all__logged("test_source_read_0" ,[
      ("a file the source account cannot read" ,permission__list(Test.plan__make(source ,destination ,[b"a"] ,observe=file_closed ,operation="copy")) == ["a/f"])
      ,("a directory it cannot list" ,permission__list(Test.plan__make(source ,destination ,[b"a"] ,observe=directory_closed ,operation="copy")) == ["a/x"])
      ,("the owner's bits decide, not the others'" ,permission__list(Test.plan__make(source ,destination ,[b"a"] ,observe=other_closed ,operation="copy")) == [])
    ])
  finally:
    place.close()

def test_source_search_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"d": None ,"d/e": None ,"d/e/f": b"f"})
  try:
    observe = Fixture.observe__make(directory={"d": {"st_mode": 0o040600}})
    return Fixture.all__logged("test_source_search_0" ,[
      ("a directory above the item it cannot search" ,permission__list(Test.plan__make(source ,destination ,[b"d/e/f"] ,observe=observe ,operation="copy")) == ["d"])
    ])
  finally:
    place.close()

def test_move_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/f": b"f" ,"b": None ,"b/x": None ,"b/x/g": b"g"})
  try:
    parent_closed = Fixture.observe__make(directory={"a": {"st_mode": 0o040555}})
    directory_unwritable = Fixture.observe__make(stat={"b/x": {"st_mode": 0o040555}})
    other_filesystem = Fixture.observe__make(stat={"b/x": {"st_mode": 0o040755} ,"b": {"st_mode": 0o040555}} ,is__same_filesystem=False)
    return Fixture.all__logged("test_move_0" ,[
      ("a move from a directory it cannot write" ,permission__list(Test.plan__make(source ,destination ,[b"a/f"] ,observe=parent_closed)) == ["a"])
      ,("a copy from the same directory" ,permission__list(Test.plan__make(source ,destination ,[b"a/f"] ,observe=parent_closed ,operation="copy")) == [])
      ,("a directory moved needs write on itself" ,permission__list(Test.plan__make(source ,destination ,[b"b/x"] ,observe=directory_unwritable)) == ["b/x"])
      ,("between two file systems, each directory emptied needs write" ,permission__list(Test.plan__make(source ,destination ,[b"b"] ,observe=other_filesystem)) == ["b"])
    ])
  finally:
    place.close()

def test_destination_0(io):
  place ,server ,source ,destination ,ss ,sd = setup({"a": None ,"a/old": b"new"} ,{"to/old": b"old" ,"to/sub": None})
  try:
    unwritable = Fixture.observe__make(directory={"to": {"st_mode": 0o040555}})
    sticky = Fixture.observe__make(directory={"to": {"st_mode": 0o041777 ,"st_uid": OTHER}} ,stat={"to/old": {"st_uid": OTHER}})
    sticky_own = Fixture.observe__make(directory={"to": {"st_mode": 0o041777 ,"st_uid": OTHER}})
    return Fixture.all__logged("test_destination_0" ,[
      ("a destination directory it cannot write" ,permission__list(Test.plan__make(source ,destination ,[b"a/old"] ,observe=unwritable ,collision="rename")) == ["to"])
      ,("the sticky bit keeps another's entry" ,permission__list(Test.plan__make(source ,destination ,[b"a/old"] ,observe=sticky ,collision="replace")) == ["to/old"])
      ,("the sticky bit lets its own be replaced" ,permission__list(Test.plan__make(source ,destination ,[b"a/old"] ,observe=sticky_own ,collision="replace")) == [])
    ])
  finally:
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
