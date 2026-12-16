#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Plan_1

The refusals of Check whose conditions an account cannot set up: ownership
(an entry owned by another account), mount_point (a file system mounted below
an item), immutable (the immutable and append-only attributes), and space (a
destination file system too small). Each is given to the planner through its
test argument, an Observe that answers as the system does except for the
values the test changes, so these tests run under any account; see
document/design_test-sandbox.html.
"""

import sys ,os

import Mosaic
import Fixture
import Kernel

Test = Fixture.module("Transfer·Plan_0")


def test_ownership_0(io):
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/mine": b"m" ,"a/theirs": b"t"})
  try:
    observe = Fixture.observe__make(stat={"a/theirs": {"st_uid": 4321}})
    plan = Test.plan__make(source ,destination ,[b"a"] ,observe=observe)
    return Fixture.all__logged("test_ownership_0" ,[
      ("ownership" ,Test.list__reason(plan) == [("ownership" ,"a/theirs")])
    ])
  finally:
    place.close()

def test_mount_point_0(io):
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/m": None ,"a/m/inside": b"i" ,"b": None})
  try:
    observe = Fixture.observe__make(statx={"a/m": {"mnt_id": source.mnt_id_store + 1}})
    plan = Test.plan__make(source ,destination ,[b"a"] ,observe=observe)
    list_path = [os.fsdecode(p) for p ,k in plan.list_entry_source]
    return Fixture.all__logged("test_mount_point_0" ,[
      ("mount_point" ,Test.list__reason(plan) == [("mount_point" ,"a/m")])
      ,("not walked into" ,"a/m/inside" not in list_path)
    ])
  finally:
    place.close()

def test_immutable_0(io):
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/i": b"i" ,"a/p": b"p" ,"a/f": b"f"})
  try:
    observe = Fixture.observe__make(statx={
      "a/i": {"attributes": Kernel.STATX_ATTR_IMMUTABLE}
      ,"a/p": {"attributes": Kernel.STATX_ATTR_APPEND}
    })
    plan = Test.plan__make(source ,destination ,[b"a"] ,observe=observe)
    return Fixture.all__logged("test_immutable_0" ,[
      ("immutable and append-only" ,Test.list__reason(plan) == [("immutable" ,"a/i") ,("immutable" ,"a/p")])
    ])
  finally:
    place.close()

def test_space_0(io):
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/big": b"x" * (2 * 1024 * 1024) ,"a/small": b"s"})
  try:
    small = Fixture.observe__make(statvfs={"f_bavail": 256 ,"f_frsize": 4096 ,"f_favail": 1000 ,"f_files": 1000})
    plan_big = Test.plan__make(source ,destination ,[b"a/big"] ,operation="copy" ,observe=small)
    other_filesystem = Fixture.observe__make(is__same_filesystem=False)
    plan_small = Test.plan__make(source ,destination ,[b"a/small"] ,operation="move" ,observe=other_filesystem)
    no_inode = Fixture.observe__make(statvfs={"f_favail": 0 ,"f_files": 1000})
    plan_inode = Test.plan__make(source ,destination ,[b"a/small"] ,operation="copy" ,observe=no_inode)
    same = Test.plan__make(source ,destination ,[b"a/big"] ,operation="move")
    return Fixture.all__logged("test_space_0" ,[
      ("space" ,Test.list__reason(plan_big) == [("space" ,"to")])
      ,("a move between two file systems is checked, and fits" ,Test.list__reason(plan_small) == [] and plan_small.is__same_filesystem is False and plan_small.space_needed > 0)
      ,("inodes" ,Test.list__reason(plan_inode) == [("space" ,"to")])
      ,("a move within one file system needs no space" ,Test.list__reason(same) == [] and same.space_needed == 0)
    ])
  finally:
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
