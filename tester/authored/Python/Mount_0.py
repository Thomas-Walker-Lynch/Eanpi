#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_0

Presentation, through a FUSE mount, acting from child processes under the
uids under test: owners through the map; a process whose uid the map does
not carry is refused a create with EOVERFLOW; a member of the owner's group
reads by group bits, and one outside it is refused; setuid has no effect,
under nosuid; the mount is named fuse.Eanpi. Also the control socket and
the Eanpi command against a running server.

Needs root and /dev/fuse; without them each test fails, logging why.
"""

import sys ,os ,shutil ,subprocess ,json

import Mosaic
import Fixture
import Control

INSIDE = (5000 ,5000)
U = Fixture.OUTSIDE_UID
OTHER = Fixture.OUTSIDE_OTHER


def setup():
  place = Fixture.Place()
  running = Fixture.ServerRunning(place)
  target ,store = running.mount("home" ,INSIDE ,(U ,U))
  return place ,running ,target ,store

def teardown(place ,running):
  running.stop()
  place.close()


def test_presentation_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_presentation_0" ,problem)
  place ,running ,target ,store = setup()
  try:
    with open(os.path.join(store ,"own") ,"w") as f: f.write("own")
    os.chown(os.path.join(store ,"own") ,*INSIDE)
    with open(os.path.join(store ,"stranger") ,"w") as f: f.write("x")
    os.chown(os.path.join(store ,"stranger") ,4321 ,4321)
    os.mkdir(os.path.join(store ,"open") ,0o777)
    os.chmod(os.path.join(store ,"open") ,0o777)
    os.chown(os.path.join(store ,"open") ,*INSIDE)
    code = f"""
import os ,errno ,json
t = {target!r}
r = {{}}
st = os.stat(os.path.join(t ,"own")); r["own"] = [st.st_uid ,st.st_gid]
st = os.stat(os.path.join(t ,"stranger")); r["stranger"] = [st.st_uid ,st.st_gid]
with open(os.path.join(t ,"made") ,"w") as f: f.write("made")
st = os.stat(os.path.join(t ,"made")); r["made"] = [st.st_uid ,st.st_gid ,st.st_mode & 0o777]
os.mkdir(os.path.join(t ,"dir"))
print(json.dumps(r))
"""
    child = Fixture.child__run(code ,U ,U)
    r = json.loads(child.stdout) if child.returncode == 0 else {}
    st_made = os.stat(os.path.join(store ,"made")) if os.path.exists(os.path.join(store ,"made")) else None
    code_other = f"""
import os ,errno
try:
  open(os.path.join({target!r} ,"open" ,"x") ,"w")
  print("made")
except OSError as e:
  print(errno.errorcode[e.errno])
"""
    other = Fixture.child__run(code_other ,OTHER ,OTHER)
    return Fixture.all__logged("test_presentation_0" ,[
      ("child ran" ,child.returncode == 0 or Mosaic.Logger.message("test_presentation_0" ,child.stderr))
      ,("owner through the map" ,r.get("own") == [U ,U])
      ,("not carried is overflow" ,r.get("stranger") == [65534 ,65534])
      ,("made: presented owner" ,r.get("made") == [U ,U ,0o644])
      ,("made: inside owner" ,st_made is not None and (st_made.st_uid ,st_made.st_gid) == INSIDE)
      ,("uid not in the map: EOVERFLOW" ,other.stdout.strip() == "EOVERFLOW" and not os.path.exists(os.path.join(store ,"open" ,"x")))
    ])
  finally:
    teardown(place ,running)

def test_group_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_group_0" ,problem)
  place ,running ,target ,store = setup()
  try:
    os.chmod(store ,0o750)
    with open(os.path.join(store ,"shared") ,"w") as f: f.write("by group")
    os.chown(os.path.join(store ,"shared") ,*INSIDE)
    os.chmod(os.path.join(store ,"shared") ,0o640)
    code = f"""
import errno
try:
  print(open({os.path.join(target ,'shared')!r}).read())
except OSError as e:
  print(errno.errorcode[e.errno])
"""
    member = Fixture.child__run(code ,OTHER ,OTHER ,groups=[OTHER ,U])
    stranger = Fixture.child__run(code ,OTHER ,OTHER ,groups=[OTHER])
    return Fixture.all__logged("test_group_0" ,[
      ("a member of the owner's group reads" ,member.stdout.strip() == "by group")
      ,("one outside it is refused" ,stranger.stdout.strip() == "EACCES")
    ])
  finally:
    teardown(place ,running)

def test_nosuid_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_nosuid_0" ,problem)
  place ,running ,target ,store = setup()
  try:
    program = os.path.join(store ,"show")
    shutil.copy(shutil.which("id") ,program)
    os.chown(program ,*INSIDE)
    os.chmod(program ,0o4755)
    code = f"""
import subprocess
print(subprocess.run([{os.path.join(target ,'show')!r} ,"-u"] ,capture_output=True ,text=True).stdout.strip())
"""
    child = Fixture.child__run(code ,OTHER ,OTHER)
    line = [l for l in open("/proc/self/mountinfo").read().splitlines() if f" {target} " in l]
    return Fixture.all__logged("test_nosuid_0" ,[
      ("setuid has no effect" ,child.stdout.strip() == str(OTHER))
      ,("mounted fuse.Eanpi, nosuid, nodev" ,len(line) == 1 and "fuse.Eanpi" in line[0] and "nosuid" in line[0] and "nodev" in line[0])
    ])
  finally:
    teardown(place ,running)

def test_control_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_control_0" ,problem)
  place ,running ,target ,store = setup()
  try:
    socket = running.filepa_socket
    version = Control.version(socket)
    status = Control.status(socket)
    bad = Control.request({"command": "nonesuch"} ,socket)
    malformed = Control.request({"command": "mount"} ,socket)
    busy = Control.mount(store ,target ,INSIDE ,[(5000 ,U ,1)] ,[(5000 ,U ,1)] ,place.path("data" ,"work_home") ,socket)
    dirpa = os.path.dirname(os.path.abspath(Control.__file__))
    cli = subprocess.run([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi") ,"socket" ,socket ,"status"] ,capture_output=True ,text=True)
    cli_bad = subprocess.run([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi") ,"transfer" ,"x"] ,capture_output=True ,text=True)
    unmount = Control.unmount(target ,socket)
    status_after = Control.status(socket)
    code_child = f"""
import socket
s = socket.socket(socket.AF_UNIX ,socket.SOCK_STREAM)
try:
  s.connect({socket!r})
  s.sendall(b'{{"command": "status"}}\\n')
  print(s.makefile().readline())
except OSError as e:
  print("refused")
"""
    not_root = Fixture.child__run(code_child ,U ,U)
    return Fixture.all__logged("test_control_0" ,[
      ("version" ,version.get("status") == "ok" and version.get("version","").startswith("v"))
      ,("status lists the mount" ,[m["target"] for m in status.get("mount" ,[])] == [target] and status.get("transfer") is None)
      ,("unknown command" ,bad.get("status") == "error" and bad.get("error") == "EINVAL")
      ,("malformed" ,malformed.get("status") == "error" and malformed.get("error") == "EINVAL")
      ,("mount point taken" ,busy.get("status") == "error" and busy.get("error") == "EBUSY")
      ,("Eanpi status" ,cli.returncode == 0 and target in cli.stdout)
      ,("Eanpi given wrong arguments" ,cli_bad.returncode == 2)
      ,("unmount" ,unmount.get("status") == "ok" and status_after.get("mount") == [] and not os.path.ismount(target))
      ,("another account cannot reach the socket" ,not_root.stdout.strip() == "refused")
    ])
  finally:
    teardown(place ,running)


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
