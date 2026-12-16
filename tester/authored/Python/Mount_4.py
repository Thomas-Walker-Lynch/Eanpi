#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_4

Server death, through FUSE mounts: a server in a process of its own is
paused by the test in a transfer, after the staged record, with a
stand-in's request held; killing the server makes the held request fail
with ECONNABORTED, and a request made after fail with ENOTCONN. The dead
mounts are ended through the gate, and a server is started again; when the
Eanpi command makes the mounts again, the transfer is recovered by its
records, here undone, before the mounts are served. Then Eanpi stops the
server, which exits 0, having logged each mount, recovery and unmount.

Each server is Eanpi's Server in a process of its own, given the /dev/fuse
descriptors of mounts the Eanpi_Test gate made, and, the paused one, a hook
given to its transfers from this test; the control socket gives no way to
pass either. It logs as Eanpi_server does.

The mounts, the temporary accounts and a stand-in come from the Eanpi_Test
gate; without it, or without /dev/fuse, the test fails, logging why.
"""

import sys ,os ,time ,signal ,subprocess ,threading

import Mosaic
import Fixture
import Control

CODE_SERVER = """
import sys ,os ,threading ,time
sys.path[:0] = {list_path!r}
import importlib
import Server
Gate = importlib.import_module("Sandbox·Client")
class FuseGiven:
  def __init__(self ,dict_fd): self.dict_fd = dict_fd
  def mount(self ,mount): return self.dict_fd.pop(os.fsdecode(mount.target))
  def unmount(self ,target ,flags=0): Gate.sandbox__unmount(os.fsdecode(target))
def log(tag ,text):
  print(f"{{time.strftime('UTC %Y-%m-%d %H:%M:%S' ,time.gmtime())}} {{tag:<9}} {{text}}" ,file=sys.stderr ,flush=True)
class Paused(Server.Server):
  def transfer(self ,request ,hook=None):
    def pause(point):
      if point == "staged":
        print("paused" ,flush=True)
        threading.Event().wait()
    return Server.Server.transfer(self ,request ,pause)
server = (Paused if {is__paused!r} else Server.Server)(out=log ,fuse=FuseGiven({dict_fd!r}))
server.run({socket!r} ,{uid_admin!r})
"""


def socket__wait(path ,process ,timeout=10):
  end = time.time() + timeout
  while time.time() < end and process.poll() is None:
    try:
      if Control.version(path).get("status") == "ok": return True
    except OSError:
      time.sleep(0.05)
  return False

def is__storage_clean(storage):
  """True when a storage's stage is empty and its record has no open transfer."""
  Record = Fixture.module("Transfer·Record")
  transfer = os.path.join(storage ,"home" ,"Account-Tree" ,"transfer")
  with Record.open(os.path.join(transfer ,"record.sqlite3")) as record:
    return os.listdir(os.path.join(transfer ,"stage")) == [] and record.list__open() == []

def server__start(sandbox ,socket ,is__paused):
  """A server in a process of its own, serving two new mounts from the gate.
  Returns (process ,target_a ,target_b)."""
  target_a ,target_b = sandbox.fuse.point() ,sandbox.fuse.point()
  dict_fd = {target_a: sandbox.fuse.dict_fd.pop(os.fsencode(target_a)) ,target_b: sandbox.fuse.dict_fd.pop(os.fsencode(target_b))}
  code = CODE_SERVER.format(list_path=list(sys.path) ,is__paused=is__paused ,dict_fd=dict_fd ,socket=socket ,uid_admin=os.geteuid())
  try:
    process = subprocess.Popen([sys.executable ,"-I" ,"-c" ,code] ,pass_fds=list(dict_fd.values()) ,stdout=subprocess.PIPE ,stderr=subprocess.PIPE ,text=True)
  finally:
    for fd in dict_fd.values(): os.close(fd)
  return process ,target_a ,target_b

def test_server_death_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_server_death_0" ,problem)
  sandbox = Fixture.Sandbox()
  place = sandbox.place
  dirpa = os.path.dirname(os.path.abspath(Control.__file__))
  os.mkdir(place.path("run") ,0o700)
  socket = place.path("run" ,"control.sock")
  list_process = []
  try:
    U_A ,U_B = sandbox.account() ,sandbox.account()
    inside = Fixture.owner()
    store_a = place.store__make("a")
    store_b = place.store__make("b")
    Fixture.tree__write(store_a ,{"d": None ,"d/item": b"item"})
    Fixture.tree__write(store_b ,{"to": None})
    storage = place.storage()
    def argument(store ,target ,U):
      return (store ,target ,inside ,[(inside[0] ,U["uid"] ,1)] ,[(inside[1] ,U["gid"] ,1)] ,storage)

    paused ,target_a ,target_b = server__start(sandbox ,socket ,True)
    list_process.append(paused)
    is__up = socket__wait(socket ,paused)
    mount_a = Control.mount(*argument(store_a ,target_a ,U_A) ,filepa_socket=socket)
    mount_b = Control.mount(*argument(store_b ,target_b ,U_B) ,filepa_socket=socket)
    box = {}
    def transfer():
      try:
        box["reply"] = Control.transfer("D1" ,"move" ,target_a ,[b"d/item"] ,target_b ,b"to" ,filepa_socket=socket)
      except (OSError ,ValueError) as e:
        box["error"] = e
    thread = threading.Thread(target=transfer ,daemon=True)
    thread.start()
    is__paused = paused.stdout.readline().strip() == "paused"
    staged_a = os.listdir(os.path.join(store_a ,"d"))
    as_a = sandbox.stand_in(U_A)
    worker = as_a.start("stat" ,path=os.path.join(target_a ,"d" ,"item")).get("worker")
    held = 0
    end = time.time() + 10
    while time.time() < end and held < 1:
      held = (Control.status(socket).get("transfer") or {}).get("held" ,0)
      time.sleep(0.05)
    paused.send_signal(signal.SIGKILL)
    paused.wait(10)
    end_worker = as_a.wait(worker ,10)
    after = as_a.stat(os.path.join(target_a ,"d"))
    thread.join(10)
    Gate = Fixture.gate()
    for target in (target_a ,target_b):
      Gate.sandbox__unmount(target)

    server ,target_a ,target_b = server__start(sandbox ,socket ,False)
    list_process.append(server)
    is__up_again = socket__wait(socket ,server)
    def Eanpi(*argument):
      return subprocess.run([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi") ,"socket" ,socket] + [str(a) for a in argument] ,capture_output=True ,text=True)
    cli_a = Eanpi("mount" ,store_a ,target_a ,"owner" ,*inside ,"uid" ,inside[0] ,U_A["uid"] ,1 ,"gid" ,inside[1] ,U_A["gid"] ,1 ,"storage" ,storage)
    cli_b = Eanpi("mount" ,store_b ,target_b ,"owner" ,*inside ,"uid" ,inside[0] ,U_B["uid"] ,1 ,"gid" ,inside[1] ,U_B["gid"] ,1 ,"storage" ,storage)
    seen = as_a.read(os.path.join(target_a ,"d" ,"item"))
    list_to = os.listdir(os.path.join(store_b ,"to"))
    is__clean = is__storage_clean(storage)
    cli_move = Eanpi("transfer" ,"D2" ,"move" ,target_a ,"d/item" ,"to" ,target_b ,"to")
    cli_stop = Eanpi("stop")
    server.wait(30)
    log = server.stderr.read()
    return Fixture.all__logged("test_server_death_0" ,[
      ("the paused server up" ,is__up)
      ,("mounted" ,mount_a.get("status") == "ok" and mount_b.get("status") == "ok")
      ,("paused after staged, the item in the stage" ,is__paused and staged_a == [])
      ,("the stand-in's request held" ,held >= 1)
      ,("killed: the held request ECONNABORTED" ,Fixture.answer__errno(end_worker.get("answer") or {}) == "ECONNABORTED")
      ,("a request after: ENOTCONN" ,Fixture.answer__errno(after) == "ENOTCONN")
      ,("the transfer's caller sees no reply" ,"error" in box)
      ,("a server again" ,is__up_again)
      ,("mounts made again" ,cli_a.returncode == 0 and cli_b.returncode == 0)
      ,("recovered at the destination's mount: undone" ,"D1: undone" in cli_b.stdout)
      ,("the item back, served" ,seen.get("data") == b"item" and list_to == [])
      ,("stage empty, no open transfer" ,is__clean)
      ,("Eanpi transfer" ,cli_move.returncode == 0 and "placed     d/item -> to/item" in cli_move.stdout and os.path.exists(os.path.join(store_b ,"to" ,"item")))
      ,("Eanpi stop" ,cli_stop.returncode == 0 and server.returncode == 0)
      ,("logged" ,all(word in log for word in ("mount " ,"recovery" ,"transfer  D2 move done" ,"unmount ")))
      ,("unmounted" ,not os.path.ismount(target_a) and not os.path.ismount(target_b))
    ])
  finally:
    for p in list_process:
      if p.poll() is None: p.kill()
    sandbox.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
