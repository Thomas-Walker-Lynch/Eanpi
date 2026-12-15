#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Mount_4

Server death, through FUSE mounts: a server in a process of its own is
paused by the test in a transfer, after the staged record, with a child's
request held; killing the server makes the child's held request fail with
ECONNABORTED, and a request made after fail with ENOTCONN. The dead mounts are ended with umount -l, and Eanpi_server is
started again; when the Eanpi command makes the mounts again, the transfer
is recovered by its journal, here undone, before the mounts are served.
Then Eanpi stops the server, which exits 0, having logged each mount,
recovery and unmount.

The paused server is Eanpi's Server with a hook given to its transfers,
from this test; the control socket gives no way to pass one.

Needs root and /dev/fuse; without them the test fails, logging why.
"""

import sys ,os ,time ,signal ,subprocess ,threading

import Mosaic
import Fixture
import Control

INSIDE_A = (5000 ,5000)
INSIDE_B = (5001 ,5001)
U = Fixture.OUTSIDE_UID

CODE_SERVER = """
import sys ,threading
sys.path.insert(0 ,{dirpa!r})
import Server
class Paused(Server.Server):
  def transfer(self ,request ,hook=None):
    def pause(point):
      if point == "staged":
        print("paused" ,flush=True)
        threading.Event().wait()
    return Server.Server.transfer(self ,request ,pause)
Paused().run({socket!r})
"""

CODE_CHILD = """
import os ,errno
try:
  os.stat({path!r})
  print("answered")
except OSError as e:
  print(errno.errorcode[e.errno])
"""


def socket__wait(path ,process ,timeout=10):
  end = time.time() + timeout
  while time.time() < end and process.poll() is None:
    try:
      if Control.version(path).get("status") == "ok": return True
    except OSError:
      time.sleep(0.05)
  return False

def test_server_death_0(io):
  problem = Fixture.mount__problem()
  if problem: return Fixture.not_run("test_server_death_0" ,problem)
  place = Fixture.Place()
  dirpa = os.path.dirname(os.path.abspath(Control.__file__))
  os.mkdir(place.path("run") ,0o700)
  socket = place.path("run" ,"control.sock")
  list_process = []
  try:
    store_a = place.store__make("a")
    store_b = place.store__make("b")
    os.chown(store_a ,*INSIDE_A)
    os.chown(store_b ,*INSIDE_B)
    Fixture.tree__write(store_a ,{"d": None ,"d/item": b"item"} ,INSIDE_A)
    Fixture.tree__write(store_b ,{"to": None} ,INSIDE_B)
    work_a ,work_b = place.work__make("work_a") ,place.work__make("work_b")
    target_a ,target_b = place.target__make("mount_a") ,place.target__make("mount_b")
    argument_a = (store_a ,target_a ,INSIDE_A ,[(5000 ,U ,1)] ,[(5000 ,U ,1)] ,work_a)
    argument_b = (store_b ,target_b ,INSIDE_B ,[(5001 ,1501 ,1)] ,[(5001 ,1501 ,1)] ,work_b)

    paused = subprocess.Popen([sys.executable ,"-I" ,"-c" ,CODE_SERVER.format(dirpa=dirpa ,socket=socket)] ,stdout=subprocess.PIPE ,stderr=subprocess.PIPE ,text=True)
    list_process.append(paused)
    is__up = socket__wait(socket ,paused)
    mount_a = Control.mount(*argument_a ,filepa_socket=socket)
    mount_b = Control.mount(*argument_b ,filepa_socket=socket)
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
    child = Fixture.child__run(CODE_CHILD.format(path=os.path.join(target_a ,"d" ,"item")) ,wait=False)
    list_process.append(child)
    held = 0
    end = time.time() + 10
    while time.time() < end and held < 1:
      held = (Control.status(socket).get("transfer") or {}).get("held" ,0)
      time.sleep(0.05)
    paused.send_signal(signal.SIGKILL)
    paused.wait(10)
    out_child ,err_child = child.communicate(timeout=10)
    after = Fixture.child__run(CODE_CHILD.format(path=os.path.join(target_a ,"d")))
    thread.join(10)
    for target in (target_a ,target_b):
      subprocess.run(["umount" ,"-l" ,target] ,stdout=subprocess.DEVNULL ,stderr=subprocess.DEVNULL)

    server = subprocess.Popen([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi_server") ,"run" ,"socket" ,socket] ,stdout=subprocess.PIPE ,stderr=subprocess.PIPE ,text=True)
    list_process.append(server)
    is__up_again = socket__wait(socket ,server)
    def Eanpi(*argument):
      return subprocess.run([sys.executable ,"-B" ,os.path.join(dirpa ,"Eanpi") ,"socket" ,socket] + [str(a) for a in argument] ,capture_output=True ,text=True)
    cli_a = Eanpi("mount" ,store_a ,target_a ,"owner" ,5000 ,5000 ,"uid" ,5000 ,U ,1 ,"gid" ,5000 ,U ,1 ,"work" ,work_a)
    cli_b = Eanpi("mount" ,store_b ,target_b ,"owner" ,5001 ,5001 ,"uid" ,5001 ,1501 ,1 ,"gid" ,5001 ,1501 ,1 ,"work" ,work_b)
    seen = Fixture.child__run(f"import os; print(open({os.path.join(target_a ,'d' ,'item')!r}).read())")
    list_to = os.listdir(os.path.join(store_b ,"to"))
    cli_move = Eanpi("transfer" ,"D2" ,"move" ,target_a ,"d/item" ,"to" ,target_b ,"to")
    cli_stop = Eanpi("stop")
    server.wait(20)
    log = server.stderr.read()
    return Fixture.all__logged("test_server_death_0" ,[
      ("the paused server up" ,is__up)
      ,("mounted" ,mount_a.get("status") == "ok" and mount_b.get("status") == "ok")
      ,("paused after staged, the item in the stage" ,is__paused and staged_a == [])
      ,("the child's request held" ,held >= 1)
      ,("killed: the held request ECONNABORTED" ,out_child.strip() == "ECONNABORTED")
      ,("a request after: ENOTCONN" ,after.stdout.strip() == "ENOTCONN")
      ,("the transfer's caller sees no reply" ,"error" in box)
      ,("a server again" ,is__up_again)
      ,("mounts made again" ,cli_a.returncode == 0 and cli_b.returncode == 0)
      ,("recovered at the destination's mount: undone" ,"D1: undone" in cli_b.stdout)
      ,("the item back, served" ,seen.stdout.strip() == "item" and list_to == [])
      ,("journal and stage empty" ,os.listdir(os.path.join(work_b ,"journal")) == [] and os.listdir(os.path.join(work_b ,"stage")) == [])
      ,("Eanpi transfer" ,cli_move.returncode == 0 and "placed     d/item -> to/item" in cli_move.stdout and os.path.exists(os.path.join(store_b ,"to" ,"item")))
      ,("Eanpi stop" ,cli_stop.returncode == 0 and server.returncode == 0)
      ,("logged" ,all(word in log for word in ("mount " ,"recovery" ,"transfer  D2 move done" ,"unmount ")))
      ,("unmounted" ,not os.path.ismount(target_a) and not os.path.ismount(target_b))
    ])
  finally:
    for p in list_process:
      if p.poll() is None: p.kill()
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
