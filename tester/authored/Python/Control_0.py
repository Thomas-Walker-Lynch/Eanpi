#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Control_0

The control socket, with no mount: a server running under the tester's
account, given that account's uid as the administrator's through its test
argument, answers version and status; a connection from any other uid is
refused; a socket directory not owned by the administrator refuses to
start; and a failure in the server that no check foresaw, or a reply that
cannot be written, is answered with an error, never a closed connection. In
use the administrator is root.
"""

import sys ,os ,errno ,json

import Mosaic
import Fixture
import Control
import Server


def test_answer_0(io):
  place = Fixture.Place()
  running = Fixture.ServerRunning(place ,uid_admin=os.geteuid())
  try:
    version = Control.version(running.filepa_socket)
    status = Control.status(running.filepa_socket)
    return Fixture.all__logged("test_answer_0" ,[
      ("version" ,version.get("status") == "ok" and "version" in version)
      ,("status, with no mount" ,status.get("status") == "ok" and status.get("mount") == [])
    ])
  finally:
    running.stop()
    place.close()

def test_refuse_peer_0(io):
  place = Fixture.Place()
  running = Fixture.ServerRunning(place ,uid_admin=os.geteuid())
  try:
    running.server.control.uid_admin = os.geteuid() + 1
    reply = Control.version(running.filepa_socket)
    return Fixture.all__logged("test_refuse_peer_0" ,[
      ("a connection from another uid is refused" ,reply.get("status") == "error" and reply.get("error") == "EPERM")
    ])
  finally:
    running.server.control.uid_admin = os.geteuid()
    running.stop()
    place.close()

def test_refuse_directory_0(io):
  place = Fixture.Place()
  try:
    os.mkdir(place.path("run") ,0o700)
    control = Control.ControlServer(Server.Server() ,place.path("run" ,"control.sock") ,uid_admin=os.geteuid() + 1)
    try:
      control.start()
      return Fixture.all__logged("test_refuse_directory_0" ,[("refused" ,False)])
    except OSError as e:
      return Fixture.all__logged("test_refuse_directory_0" ,[
        ("a directory not the administrator's" ,e.errno == errno.EPERM)
      ])
  finally:
    place.close()

def test_failure_answered_0(io):
  """A request whose handling fails with an exception that is not an
  OSError is answered: error EIO, naming the exception, its traceback in
  the server's log and not in the reply. Before pass 9 the connection was
  closed without a reply."""
  place = Fixture.Place()
  running = Fixture.ServerRunning(place ,uid_admin=os.geteuid())
  list_log = []
  try:
    def version__failing():
      raise RuntimeError("injected")
    running.server.version = version__failing
    running.server.out = lambda tag ,text: list_log.append((tag ,text))
    reply = Control.version(running.filepa_socket)
    del running.server.version
    after = Control.version(running.filepa_socket)
    return Fixture.all__logged("test_failure_answered_0" ,[
      ("answered with error EIO" ,reply.get("status") == "error" and reply.get("error") == "EIO")
      ,("the message names the exception" ,"RuntimeError: injected" in reply.get("message" ,""))
      ,("no traceback in the reply" ,"trace" not in reply)
      ,("the traceback in the log" ,any(tag == "trace" and "Traceback" in text for tag ,text in list_log))
      ,("the server answers after" ,after.get("status") == "ok")
    ])
  finally:
    running.stop()
    place.close()

def test_reply_unwritable_0(io):
  """A reply that cannot be written as JSON is sent as an error saying so."""
  reply = json.loads(Control.reply__text({"status": "ok" ,"value": b"bytes"}))
  good = json.loads(Control.reply__text({"status": "ok"}))
  return Fixture.all__logged("test_reply_unwritable_0" ,[
    ("an error EIO" ,reply.get("status") == "error" and reply.get("error") == "EIO")
    ,("saying why" ,"TypeError" in reply.get("message" ,""))
    ,("a writable reply as it is" ,good == {"status": "ok"})
  ])


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
