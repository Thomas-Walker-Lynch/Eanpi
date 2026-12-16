#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Control_0

The control socket, with no mount: a server running under the tester's
account, given that account's uid as the administrator's through its test
argument, answers version and status; a connection from any other uid is
refused; and a socket directory not owned by the administrator refuses to
start. In use the administrator is root.
"""

import sys ,os ,errno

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


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
