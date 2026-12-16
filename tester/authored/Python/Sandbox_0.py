#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox_0

The Eanpi_Test gate holds to its sandbox. Its guard refuses a mount point
outside the sandbox, one in it that has no mount the gate made, the
temporary account of another account, and more accounts or mounts than the
constraints allow; and a stand-in refuses a path that leaves the sandbox,
through .. or through a link, and follows no link at the last name. Then
sandbox clear leaves no temporary account, mount or mount point.

Needs the Eanpi_Test gate and /dev/fuse; without them each test fails,
logging why.
"""

import sys ,os ,struct

import cbor2

import Mosaic
import Fixture


def is__refused(test_name ,compose ,word):
  """True when the gate refuses the journal compose makes, with word in what
  it says; what it said goes to the test log."""
  Gate = Fixture.gate()
  try:
    value = Gate.call(compose)
  except Gate.GateError as e:
    Mosaic.Logger.message(test_name ,f"refused, as it is to be: {e}")
    return word in str(e)
  Mosaic.Logger.message(test_name ,f"not refused; the result: {value!r}")
  if isinstance(value ,dict) and isinstance(value.get("fuse") ,int): os.close(value["fuse"])
  return False

def test_guard_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_guard_0" ,problem)
  sandbox = Fixture.Sandbox()
  try:
    uid = os.getuid()
    os.mkdir(os.path.join(sandbox.dirpa ,"mount_99"))
    list__account = [sandbox.account() for _ in range(8)]
    outside = is__refused("test_guard_0" ,lambda j: j.sandbox__unmount("/tmp") ,"constraint-broken")
    unmounted = is__refused("test_guard_0" ,lambda j: j.sandbox__unmount(os.path.join(sandbox.dirpa ,"mount_99")) ,"validity-broken")
    other = is__refused("test_guard_0" ,lambda j: j.account__stand_in(f"eanpi_test_{uid + 1}_1" ,j.declare("s" ,"stand_in")) ,"constraint-broken")
    not_made = is__refused("test_guard_0" ,lambda j: j.account__stand_in(f"eanpi_test_{uid}_99" ,j.declare("s" ,"stand_in")) ,"validity-broken")
    too_many = is__refused("test_guard_0" ,lambda j: j.account__make(j.declare("a" ,"account")) ,"count_max__account")
    def mounts(j):
      for k in range(9):
        j.sandbox__mount(j.declare(f"m{k}" ,"mount"))
      return None
    too_many_mount = is__refused("test_guard_0" ,mounts ,"count_max__mount")
    return Fixture.all__logged("test_guard_0" ,[
      ("eight accounts made" ,len(list__account) == 8)
      ,("a mount point outside the sandbox" ,outside)
      ,("a mount point with no mount the gate made" ,unmounted)
      ,("another account's temporary account" ,other)
      ,("a temporary account never made" ,not_made)
      ,("a ninth account" ,too_many)
      ,("nine mounts" ,too_many_mount)
    ])
  finally:
    sandbox.close()

def raw(stand_in ,request):
  "sends a request as it is, its paths unchanged"
  data = cbor2.dumps(request)
  stand_in.socket.sendall(struct.pack(">I" ,len(data)) + data)
  (length ,) = struct.unpack(">I" ,stand_in.recv(4))
  return cbor2.loads(stand_in.recv(length))

def test_beneath_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_beneath_0" ,problem)
  sandbox = Fixture.Sandbox()
  try:
    U = sandbox.account()
    as_u = sandbox.stand_in(U)
    place = os.path.relpath(sandbox.place.base ,sandbox.dirpa)
    os.symlink("/etc" ,os.path.join(sandbox.place.base ,"to_etc"))
    os.symlink("/etc/hostname" ,os.path.join(sandbox.place.base ,"to_hostname"))
    with open(os.path.join(sandbox.place.base ,"here") ,"w") as f: f.write("here")
    os.chmod(os.path.join(sandbox.place.base ,"here") ,0o644)
    up = raw(as_u ,{"op": "read" ,"path": "../../../../../../etc/hostname"})
    up_inside = raw(as_u ,{"op": "listdir" ,"path": f"{place}/../.."})
    absolute = raw(as_u ,{"op": "read" ,"path": "/etc/hostname"})
    through_link = raw(as_u ,{"op": "listdir" ,"path": f"{place}/to_etc"})
    last_link = raw(as_u ,{"op": "read" ,"path": f"{place}/to_hostname"})
    written = raw(as_u ,{"op": "write" ,"path": f"{place}/to_etc/x" ,"data": b"x"})
    here = raw(as_u ,{"op": "read" ,"path": f"{place}/here"})
    return Fixture.all__logged("test_beneath_0" ,[
      ("up through .." ,up.get("errno") == "EXDEV")
      ,("up through .. from inside" ,up_inside.get("errno") == "EXDEV")
      ,("an absolute path" ,absolute.get("errno") == "EXDEV")
      ,("through a link out" ,through_link.get("errno") == "EXDEV")
      ,("no link followed at the last name" ,last_link.get("errno") == "ELOOP")
      ,("no write through a link out" ,written.get("errno") == "EXDEV")
      ,("a file beneath it read" ,here.get("data") == b"here")
    ])
  finally:
    sandbox.close()

def test_clear_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_clear_0" ,problem)
  sandbox = Fixture.Sandbox()
  Gate = Fixture.gate()
  try:
    U = sandbox.account()
    sandbox.account(join=U)
    sandbox.stand_in(U)
    point = sandbox.fuse.point()
    sandbox.fuse.close()
    clear = Gate.sandbox__clear()
    import pwd
    left = [e.pw_name for e in pwd.getpwall() if e.pw_name.startswith(f"eanpi_test_{os.getuid()}_")]
    mounted = [l for l in open("/proc/self/mountinfo").read().splitlines() if " Eanpi_Test " in l and sandbox.dirpa in l]
    return Fixture.all__logged("test_clear_0" ,[
      ("cleared: a stand-in, a mount, two accounts" ,clear == {"count_of__process": 1 ,"count_of__mount": 1 ,"count_of__account": 2})
      ,("no temporary account left" ,left == [])
      ,("no mount left" ,mounted == [])
      ,("the mount point removed" ,not os.path.exists(point))
    ])
  finally:
    sandbox.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
