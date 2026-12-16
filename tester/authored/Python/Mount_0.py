#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_0

Presentation, through a FUSE mount, acting from stand-ins under temporary
accounts: owners through the map; a process whose uid the map does not
carry is refused a create with EOVERFLOW; a member of the owner's group
reads by group bits, and one outside it is refused; setuid has no effect,
under nosuid; the mount is named fuse.Eanpi. Also the control socket and
the Eanpi command against a running server.

The stores are the tester's own, mapped to a temporary account, U. The
mounts, the temporary accounts and their stand-ins come from the Eanpi_Test
gate; without it, or without /dev/fuse, each test fails, logging why.
"""

import sys ,os ,shutil ,subprocess

import Mosaic
import Fixture
import Control


def setup(sandbox ,outside):
  running = Fixture.ServerRunning(sandbox.place ,uid_admin=os.geteuid() ,fuse=sandbox.fuse)
  target ,store = running.mount("home" ,Fixture.owner() ,(outside["uid"] ,outside["gid"]))
  return running ,target ,store


def test_presentation_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_presentation_0" ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    OTHER = sandbox.account()
    running ,target ,store = setup(sandbox ,U)
    as_u ,as_other = sandbox.stand_in(U) ,sandbox.stand_in(OTHER)
    with open(os.path.join(store ,"own") ,"w") as f: f.write("own")
    os.mkdir(os.path.join(store ,"open"))
    os.chmod(os.path.join(store ,"open") ,0o777)
    # the stranger reaches the store directly, to leave a file of its own there
    os.chmod(sandbox.place.storage() ,0o711)
    stranger = as_other.write(os.path.join(store ,"open" ,"stranger") ,b"x")
    own = as_u.stat(os.path.join(target ,"own"))
    seen_stranger = as_u.stat(os.path.join(target ,"open" ,"stranger"))
    made = as_u.write(os.path.join(target ,"made") ,b"made")
    st_made_outside = as_u.stat(os.path.join(target ,"made"))
    made_dir = as_u.mkdir(os.path.join(target ,"dir"))
    st_made = os.stat(os.path.join(store ,"made")) if os.path.exists(os.path.join(store ,"made")) else None
    other = as_other.write(os.path.join(target ,"open" ,"x") ,b"x")
    return Fixture.all__logged("test_presentation_0" ,[
      ("a stranger's file in the store" ,stranger.get("ok") is True)
      ,("owner through the map" ,(own.get("uid") ,own.get("gid")) == (U["uid"] ,U["gid"]))
      ,("not carried is overflow" ,(seen_stranger.get("uid") ,seen_stranger.get("gid")) == (65534 ,65534))
      ,("made: presented owner" ,made.get("ok") is True and made_dir.get("ok") is True
        and (st_made_outside.get("uid") ,st_made_outside.get("gid") ,(st_made_outside.get("mode") or 0) & 0o777) == (U["uid"] ,U["gid"] ,0o644))
      ,("made: inside owner" ,st_made is not None and (st_made.st_uid ,st_made.st_gid) == Fixture.owner())
      ,("uid not in the map: EOVERFLOW" ,Fixture.answer__errno(other) == "EOVERFLOW" and not os.path.exists(os.path.join(store ,"open" ,"x")))
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()

def test_group_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_group_0" ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    MEMBER = sandbox.account(join=U)
    STRANGER = sandbox.account()
    running ,target ,store = setup(sandbox ,U)
    os.chmod(store ,0o750)
    with open(os.path.join(store ,"shared") ,"w") as f: f.write("by group")
    os.chmod(os.path.join(store ,"shared") ,0o640)
    member = sandbox.stand_in(MEMBER).read(os.path.join(target ,"shared"))
    stranger = sandbox.stand_in(STRANGER).read(os.path.join(target ,"shared"))
    return Fixture.all__logged("test_group_0" ,[
      ("a member of the owner's group reads" ,member.get("data") == b"by group")
      ,("one outside it is refused" ,Fixture.answer__errno(stranger) == "EACCES")
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()

def test_nosuid_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_nosuid_0" ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    OTHER = sandbox.account()
    running ,target ,store = setup(sandbox ,U)
    program = os.path.join(store ,"show")
    shutil.copy(shutil.which("id") ,program)
    os.chmod(program ,0o4755)
    ran = sandbox.stand_in(OTHER).execute(os.path.join(target ,"show") ,["show" ,"-u"])
    line = [l for l in open("/proc/self/mountinfo").read().splitlines() if f" {target} " in l]
    return Fixture.all__logged("test_nosuid_0" ,[
      ("setuid has no effect" ,ran.get("status") == 0 and ran.get("stdout" ,b"").strip() == str(OTHER["uid"]).encode())
      ,("mounted fuse.Eanpi, nosuid, nodev" ,len(line) == 1 and "fuse.Eanpi" in line[0] and "nosuid" in line[0] and "nodev" in line[0])
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()

def test_control_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_control_0" ,problem)
  sandbox = Fixture.Sandbox()
  running = None
  try:
    U = sandbox.account()
    running ,target ,store = setup(sandbox ,U)
    socket = running.filepa_socket
    place = sandbox.place
    inside = Fixture.owner()
    version = Control.version(socket)
    status = Control.status(socket)
    bad = Control.request({"command": "nonesuch"} ,socket)
    malformed = Control.request({"command": "mount"} ,socket)
    busy = Control.mount(store ,target ,inside ,[(inside[0] ,U["uid"] ,1)] ,[(inside[1] ,U["gid"] ,1)] ,place.storage() ,filepa_socket=socket)
    dirpa = os.path.dirname(os.path.abspath(Control.__file__))
    cli = subprocess.run([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi") ,"socket" ,socket ,"status"] ,capture_output=True ,text=True)
    cli_bad = subprocess.run([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi") ,"transfer" ,"x"] ,capture_output=True ,text=True)
    unmount = Control.unmount(target ,socket)
    status_after = Control.status(socket)
    not_admin = sandbox.stand_in(U).connect(socket)
    return Fixture.all__logged("test_control_0" ,[
      ("version" ,version.get("status") == "ok" and version.get("version","").startswith("v"))
      ,("status lists the mount" ,[m["target"] for m in status.get("mount" ,[])] == [target] and status.get("transfer") is None)
      ,("unknown command" ,bad.get("status") == "error" and bad.get("error") == "EINVAL")
      ,("malformed" ,malformed.get("status") == "error" and malformed.get("error") == "EINVAL")
      ,("mount point taken" ,busy.get("status") == "error" and busy.get("error") == "EBUSY")
      ,("Eanpi status" ,cli.returncode == 0 and target in cli.stdout)
      ,("Eanpi given wrong arguments" ,cli_bad.returncode == 2)
      ,("unmount" ,unmount.get("status") == "ok" and status_after.get("mount") == [] and not os.path.ismount(target))
      ,("another account cannot reach the socket" ,Fixture.answer__errno(not_admin) == "EACCES")
    ])
  finally:
    if running is not None: running.stop()
    sandbox.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
