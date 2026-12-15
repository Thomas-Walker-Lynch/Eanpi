#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Plan_1

The refusals of Check that need root to set up: ownership (an entry owned by
another account), mount_point (a file system mounted below an item),
immutable (the immutable and append-only attributes), and space (a
destination file system too small, a small tmpfs). Without root each test
fails, logging that it was not run.
"""

import sys ,os ,fcntl ,struct ,subprocess

import Mosaic
import Fixture
import Server

Plan = Fixture.module("Transfer·Plan")
Test = Fixture.module("Transfer·Plan_0")

FS_IOC_SETFLAGS = 0x40086602
FS_IMMUTABLE_FL = 0x10
FS_APPEND_FL = 0x20

def flags__set(path ,flags):
  fd = os.open(path ,os.O_RDONLY | os.O_NONBLOCK)
  try:
    fcntl.ioctl(fd ,FS_IOC_SETFLAGS ,struct.pack("l" ,flags))
  finally:
    os.close(fd)


def test_ownership_0(io):
  if Fixture.root__problem(): return Fixture.not_run("test_ownership_0" ,Fixture.root__problem())
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/mine": b"m" ,"a/theirs": b"t"})
  try:
    os.chown(os.path.join(ss ,"a/theirs") ,4321 ,4321)
    plan = Test.plan__make(source ,destination ,[b"a"])
    return Fixture.all__logged("test_ownership_0" ,[
      ("ownership" ,Test.list__reason(plan) == [("ownership" ,"a/theirs")])
    ])
  finally:
    place.close()

def test_mount_point_0(io):
  if Fixture.root__problem(): return Fixture.not_run("test_mount_point_0" ,Fixture.root__problem())
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/m": None ,"b": None})
  target = os.path.join(ss ,"a/m")
  subprocess.run(["mount" ,"-t" ,"tmpfs" ,"tmpfs" ,target] ,check=True)
  try:
    plan = Test.plan__make(source ,destination ,[b"a"])
    return Fixture.all__logged("test_mount_point_0" ,[
      ("mount_point" ,Test.list__reason(plan) == [("mount_point" ,"a/m")])
    ])
  finally:
    subprocess.run(["umount" ,target])
    place.close()

def test_immutable_0(io):
  if Fixture.root__problem(): return Fixture.not_run("test_immutable_0" ,Fixture.root__problem())
  place ,server ,source ,destination ,ss ,sd = Test.setup({"a": None ,"a/i": b"i" ,"a/p": b"p"})
  list_path = [os.path.join(ss ,"a/i") ,os.path.join(ss ,"a/p")]
  try:
    try:
      flags__set(list_path[0] ,FS_IMMUTABLE_FL)
      flags__set(list_path[1] ,FS_APPEND_FL)
    except OSError as e:
      return Fixture.not_run("test_immutable_0" ,f"the file system does not take inode flags: {e}")
    plan = Test.plan__make(source ,destination ,[b"a"])
    return Fixture.all__logged("test_immutable_0" ,[
      ("immutable and append-only" ,Test.list__reason(plan) == [("immutable" ,"a/i") ,("immutable" ,"a/p")])
    ])
  finally:
    for path in list_path:
      try:
        flags__set(path ,0)
      except OSError:
        pass
    place.close()

def test_space_0(io):
  if Fixture.root__problem(): return Fixture.not_run("test_space_0" ,Fixture.root__problem())
  place = Fixture.Place()
  small = place.path("small")
  os.mkdir(small)
  subprocess.run(["mount" ,"-t" ,"tmpfs" ,"-o" ,"size=1m,mode=0700" ,"tmpfs" ,small] ,check=True)
  try:
    server = Server.Server()
    source ,_ ,ss = Fixture.mount__record(place ,"source" ,server)
    os.mkdir(os.path.join(small ,"store"))
    os.mkdir(os.path.join(small ,"store" ,"to"))
    os.mkdir(os.path.join(small ,"work") ,0o700)
    from Mount import ChannelRecord
    server.mount__make(os.path.join(small ,"store") ,place.path("target_small") ,Fixture.owner() ,Fixture.map_uid() ,Fixture.map_gid() ,os.path.join(small ,"work") ,channel=ChannelRecord())
    destination = server.mount__find(place.path("target_small"))
    Fixture.tree__write(ss ,{"a": None ,"a/big": b"x" * (2 * 1024 * 1024) ,"a/small": b"s"})
    plan_big = Test.plan__make(source ,destination ,[b"a/big"] ,operation="copy")
    plan_small = Test.plan__make(source ,destination ,[b"a/small"] ,operation="move")
    return Fixture.all__logged("test_space_0" ,[
      ("space" ,Test.list__reason(plan_big) == [("space" ,"to")])
      ,("a move between two file systems is checked, and fits" ,Test.list__reason(plan_small) == [] and plan_small.is__same_filesystem is False and plan_small.space_needed > 0)
    ])
  finally:
    subprocess.run(["umount" ,"-l" ,small])
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
