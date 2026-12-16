# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox·Client - the tests' side of the Eanpi_Test gate.

Each function composes a journal of one Sandbox instruction through
Man-In-Grey's journal interface, gives it to the gate with Man-In-Grey's
admit, and decodes the result. What the gate, the guard and the interpreter
write on standard error is gathered, and given in GateError when the gate
refuses the journal or cannot play it, so a test's log says why.

StandIn speaks to a stand-in over the socket account__stand_in hands back;
see Sandbox·StandIn.py for its requests. It is given absolute paths, beneath
the sandbox, and sends them relative to it.

The gate is installed by Eanpi_Test_install, at FPA__GATE. The language
definition is read from Sandbox·Language.py beside this file; a gate
installed from another definition refuses the journal, and is installed
again.

This module is a library. Man-In-Grey's modules are to be on the path, as
shared/project-dependency/Man-In-Grey.init puts them.
"""

import os ,socket ,struct ,tempfile
from pathlib import Path

import cbor2

import Language
import Journal
import Journal·Interface
import Man_In_Grey
import Sandbox·Language as language_module

DIRPA__INSTALL = Path("/usr/local/lib/Eanpi_Test")
FPA__GATE = DIRPA__INSTALL / "Eanpi_Test__Gate" / "Eanpi_Test__Gate·Sandbox"
FRAME_MAX = 16 << 20


class GateError(Exception):
  """The gate refused a journal, or could not play it."""


def language_definition():
  return Language.Definition(language_module.NAME ,language_module.DEFINITION)

def gate__problem():
  "None when the gate is installed and /dev/fuse is there; otherwise what is missing"
  if not os.path.exists("/dev/fuse"):
    return "there is no /dev/fuse"
  if not os.access(FPA__GATE ,os.X_OK):
    return f"the Eanpi_Test gate is not installed at {FPA__GATE}; the administrator installs it with consumer/Eanpi_Test/Eanpi_Test_install"
  return None

def admit__quiet(journal_bytes):
  """Man-In-Grey's admit, with this process's standard error gathered
  meanwhile, as the gate's own is this process's. Returns admit's
  (status ,result ,list__fd) and what was written."""
  with tempfile.TemporaryFile() as said:
    fd__saved = os.dup(2)
    os.dup2(said.fileno() ,2)
    try:
      status ,result ,list__fd = Man_In_Grey.admit(FPA__GATE ,journal_bytes)
    finally:
      os.dup2(fd__saved ,2)
      os.close(fd__saved)
    said.seek(0)
    return status ,result ,list__fd ,said.read().decode(errors="replace")

def call(compose):
  """
  Composes a journal with compose(journal_iface), which returns the variable
  that is the result or None, and gives it to the gate. Returns the result's
  value, None when the journal declares none. Raises GateError.
  """
  journal = Journal·Interface.JournalComposed(language_definition())
  journal_iface = Journal·Interface.JournalInterface(journal)
  variable = compose(journal_iface)
  if variable is not None:
    journal_iface.result(variable)
  status ,result ,list__fd ,said = admit__quiet(journal.encode())
  if status != 0:
    for fd in list__fd: os.close(fd)
    list__line = [line for line in said.splitlines() if any(word in line for word in ("refused" ,"broken" ,"failed" ,"cannot" ,"usage"))]
    raise GateError(f"the gate {FPA__GATE.name} exited {status}: " + (" | ".join(list__line) or said.strip()))
  if not result:
    for fd in list__fd: os.close(fd)
    return None
  try:
    _ ,value = Journal.decode_result(result ,list__fd)
  except Journal.JournalError as error:
    for fd in list__fd: os.close(fd)
    raise GateError(str(error))
  return value


# --------------------------------------------------------------------------------
# the instructions

def sandbox__mount():
  "a new mount in the sandbox: {path ,fuse}, fuse its /dev/fuse descriptor, the caller's to close"
  def compose(j):
    made = j.declare("made" ,"mount")
    j.sandbox__mount(made)
    return made
  return call(compose)

def sandbox__unmount(path):
  def compose(j):
    j.sandbox__unmount(os.path.abspath(path))
    return None
  call(compose)

def account__make(join=None):
  "a new temporary account: {name ,uid ,gid}; given join, a temporary account's name, it joins that account's group"
  def compose(j):
    made = j.declare("made" ,"account")
    if join is None: j.account__make(made)
    else: j.account__make_joining(join ,made)
    return made
  return call(compose)

def account__stand_in(name ,dirpa__sandbox):
  "a StandIn running under the temporary account name"
  def compose(j):
    made = j.declare("made" ,"stand_in")
    j.account__stand_in(name ,made)
    return made
  return StandIn(call(compose) ,dirpa__sandbox)

def sandbox__clear():
  "kills the temporary accounts' processes, ends the mounts, deletes the accounts: {count_of__process ,count_of__mount ,count_of__account}"
  def compose(j):
    made = j.declare("made" ,"clear")
    j.sandbox__clear(made)
    return made
  return call(compose)


# --------------------------------------------------------------------------------
# a stand-in

class StandIn:
  """
  A stand-in, over its socket. Each function sends one request and returns
  the answer, a dict: {"ok": True ,...} or {"errno": <name>}. Paths are
  absolute, beneath the sandbox.
  """

  def __init__(self ,fd ,dirpa__sandbox ,timeout=30):
    self.socket = socket.socket(fileno=fd)
    self.socket.settimeout(timeout)
    self.dirpa__sandbox = os.path.abspath(dirpa__sandbox)

  def relative(self ,path):
    relative = os.path.relpath(os.path.abspath(path) ,self.dirpa__sandbox)
    if relative == ".." or relative.startswith("../"):
      raise ValueError(f"{path} is not beneath the sandbox {self.dirpa__sandbox}")
    return relative

  def request(self ,op ,**field):
    for key in ("path" ,"path_new"):
      if key in field: field[key] = self.relative(field[key])
    if "request" in field:
      inner = dict(field["request"])
      for key in ("path" ,"path_new"):
        if key in inner: inner[key] = self.relative(inner[key])
      field["request"] = inner
    data = cbor2.dumps({"op": op ,**field})
    self.socket.sendall(struct.pack(">I" ,len(data)) + data)
    head = self.recv(4)
    (length ,) = struct.unpack(">I" ,head)
    if length > FRAME_MAX: raise OSError("the stand-in's answer is too long")
    return cbor2.loads(self.recv(length))

  def recv(self ,count):
    data = b""
    while len(data) < count:
      part = self.socket.recv(count - len(data))
      if not part: raise ConnectionError("the stand-in closed its socket")
      data += part
    return data

  def stat(self ,path): return self.request("stat" ,path=path)
  def listdir(self ,path): return self.request("listdir" ,path=path)
  def read(self ,path): return self.request("read" ,path=path)
  def write(self ,path ,data): return self.request("write" ,path=path ,data=bytes(data))
  def mkdir(self ,path): return self.request("mkdir" ,path=path)
  def unlink(self ,path): return self.request("unlink" ,path=path)
  def rename(self ,path ,path_new): return self.request("rename" ,path=path ,path_new=path_new)
  def execute(self ,path ,argv): return self.request("execute" ,path=path ,argv=list(argv))
  def connect(self ,path): return self.request("connect" ,path=path)
  def hold(self ,path ,is__map=False): return self.request("hold" ,path=path ,map=is__map)
  def release(self ,hold): return self.request("release" ,hold=hold)

  def start(self ,op ,is__handler=False ,**field):
    "starts a worker doing one operation; returns the answer, whose worker names it"
    return self.request("start" ,request={"op": op ,**field} ,handler=is__handler)
  def poll(self ,worker): return self.request("poll" ,worker=worker)
  def signal(self ,worker ,name): return self.request("signal" ,worker=worker ,signal=name)
  def wait(self ,worker ,timeout=30):
    previous = self.socket.gettimeout()
    self.socket.settimeout(timeout + 10)
    try:
      return self.request("wait" ,worker=worker ,timeout=timeout)
    finally:
      self.socket.settimeout(previous)

  def close(self):
    self.socket.close()


def errno_of(answer):
  "the name of the error an answer carries, None for an answer that is ok"
  return None if answer.get("ok") else answer.get("errno")
