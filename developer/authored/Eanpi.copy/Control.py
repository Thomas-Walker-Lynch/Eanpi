# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Control

The control socket: its messages, the server's side, and the functions a
client calls. Account-Tree imports this module and calls the client
functions directly; the Eanpi command is a person's way to call them.

The server listens on a Unix stream socket, by default
/run/Eanpi/control.sock, in a directory owned by root with mode 0700, and
accepts a connection from root alone, by SO_PEERCRED. Each message is one
JSON object on one line, and each request has one reply. A reply has a
status: ok, or for a transfer its outcome (done, refused or cancelled); or
error, with error naming the errno or the reason, and message for a person.
A failure in the server that no check foresaw is answered too, as error EIO
with a message naming the exception, and its traceback goes to the server's
log; the connection is never closed without a reply.

  version    the server's version
  status     the mounts, the transfer running and the requests it holds, each
             recovery waiting for a store, and each transfer waiting for a
             person
  mount      store, target, owner [uid ,gid], uid_map and gid_map as lists of
             [inside ,outside ,count], storage (the storage's root), and
             continuity (new, forward, backwards, sideways or unrelated;
             new when not given); refused with EBUSY while a transfer
             involving the store waits for a person
  unmount    target
  transfer   id, operation, source (a mount point), item (a list of paths),
             destination [mount point ,path], collision, and merge when
             collision is merge; the reply comes when the transfer is over,
             and carries the sanity checks' warnings, whatever the outcome
  cancel     id, of the transfer running
  storage_leaving  storage, and cancel true to undo a transfer involving it;
             ends the storage's mounts, before an unplug
  storage_gone     storage; a transfer involving it is cancelled, and its
             mounts are ended lazily, after a drive was pulled out
  recover    storage, id, and choice: complete, rollback or keep, for a
             transfer waiting for a person
  stop       end every mount and exit; refused while a transfer runs
"""

import os ,sys ,stat ,errno ,json ,socket ,struct ,threading ,traceback

FILEPA_SOCKET_DEFAULT = "/run/Eanpi/control.sock"
SIZE_LINE_MAX = 16 * 1024 * 1024


def reply__ok(**field):
  return dict(status="ok" ,**field)

def reply__error(error ,message):
  return {"status": "error" ,"error": error ,"message": message}

def errno__name(e):
  return errno.errorcode.get(e.errno ,"EIO") if isinstance(e ,OSError) and e.errno else "EIO"


# ----------------------------------------
# the server's side

def message__answer(server ,message):
  """The reply to one message, as a dictionary."""
  import Transfer
  try:
    command = message.get("command")
    if command == "version":
      return reply__ok(version=server.version())
    if command == "status":
      return reply__ok(**server.status())
    if command == "mount":
      list_recovery = server.mount__make(
        message["store"] ,message["target"] ,message["owner"] ,message["uid_map"] ,message["gid_map"] ,message["storage"]
        ,continuity=message.get("continuity" ,"new")
      )
      return reply__ok(recovery=list_recovery)
    if command == "unmount":
      server.mount__end(message["target"])
      return reply__ok()
    if command == "transfer":
      destination = message["destination"]
      if not isinstance(destination ,list) or len(destination) != 2:
        raise ValueError("destination is [mount point ,path]")
      request = Transfer.Request(
        message["id"] ,message["operation"] ,message["source"] ,message["item"]
        ,destination[0] ,destination[1] ,message.get("collision" ,"refuse") ,message.get("merge" ,"skip")
      )
      return server.transfer(request).record()
    if command == "cancel":
      server.cancel(message["id"])
      return reply__ok()
    if command == "storage_leaving":
      return reply__ok(unmounted=server.storage_leaving(message["storage"] ,bool(message.get("cancel" ,False))))
    if command == "storage_gone":
      return reply__ok(unmounted=server.storage_gone(message["storage"]))
    if command == "recover":
      return reply__ok(outcome=server.recover(message["storage"] ,message["id"] ,message["choice"]))
    if command == "stop":
      server.stop()
      return reply__ok()
    return reply__error("EINVAL" ,f"unknown command {command!r}")
  except OSError as e:
    return reply__error(errno__name(e) ,str(e))
  except (KeyError ,ValueError ,TypeError ,IndexError ,AttributeError) as e:
    return reply__error("EINVAL" ,f"malformed message: {type(e).__name__}: {e}")
  except Exception as e:
    reply = reply__error("EIO" ,Transfer.failure__message(e))
    reply["trace"] = traceback.format_exc()
    return reply

def reply__text(reply):
  """A reply as the line sent: one JSON object. A reply that cannot be
  written as JSON is replaced by an error saying so."""
  try:
    return json.dumps(reply) + "\n"
  except (TypeError ,ValueError) as e:
    return json.dumps(reply__error("EIO" ,f"the server failed to write its reply: {type(e).__name__}: {e}")) + "\n"


class ControlServer:

  def __init__(self ,server ,filepa_socket=FILEPA_SOCKET_DEFAULT ,uid_admin=0):
    """uid_admin, a test argument, is the uid taken as the administrator's:
    the owner the socket's directory must have, and the only uid whose
    connections are accepted. In use it is root's, 0."""
    self.server = server
    self.uid_admin = uid_admin
    self.filepa_socket = os.path.abspath(filepa_socket)
    self.socket = None
    self.list_thread = []
    self.is__closed = False

  def start(self):
    directory = os.path.dirname(self.filepa_socket)
    if not os.path.isdir(directory):
      os.makedirs(directory ,mode=0o700 ,exist_ok=True)
    st = os.stat(directory)
    if st.st_uid != self.uid_admin or stat.S_IMODE(st.st_mode) != 0o700:
      raise OSError(errno.EPERM ,f"the control socket's directory {directory} is to be {'root' if self.uid_admin == 0 else 'uid ' + str(self.uid_admin)}'s with mode 0700")
    if os.path.lexists(self.filepa_socket):
      probe = socket.socket(socket.AF_UNIX ,socket.SOCK_STREAM)
      try:
        probe.connect(self.filepa_socket)
        raise OSError(errno.EADDRINUSE ,f"a server is listening on {self.filepa_socket}")
      except (ConnectionRefusedError ,FileNotFoundError):
        os.unlink(self.filepa_socket)
      finally:
        probe.close()
    self.socket = socket.socket(socket.AF_UNIX ,socket.SOCK_STREAM)
    self.socket.bind(self.filepa_socket)
    os.chmod(self.filepa_socket ,0o600)
    self.socket.listen(16)
    thread = threading.Thread(target=self.accept__loop ,name="Eanpi control" ,daemon=True)
    thread.start()

  def accept__loop(self):
    while not self.is__closed:
      try:
        connection ,_ = self.socket.accept()
      except OSError:
        return
      thread = threading.Thread(target=self.connection__serve ,args=(connection ,) ,daemon=True)
      self.list_thread.append(thread)
      thread.start()

  def connection__serve(self ,connection):
    try:
      pid ,uid ,gid = struct.unpack("3i" ,connection.getsockopt(socket.SOL_SOCKET ,socket.SO_PEERCRED ,struct.calcsize("3i")))
      if uid != self.uid_admin:
        connection.sendall((json.dumps(reply__error("EPERM" ,"the control socket accepts root alone")) + "\n").encode())
        return
      file = connection.makefile("rb")
      for line in file:
        if len(line) > SIZE_LINE_MAX: break
        try:
          message = json.loads(line)
          if not isinstance(message ,dict): raise ValueError("a message is a JSON object")
        except ValueError as e:
          reply = reply__error("EINVAL" ,f"not a JSON object: {e}")
        else:
          reply = message__answer(self.server ,message)
          for line in reply.pop("trace" ,"").splitlines(): self.server.out("trace" ,line)
        connection.sendall(reply__text(reply).encode())
    except OSError:
      pass
    finally:
      connection.close()

  def close(self):
    """Stops listening, and gives each connection a moment to send its last
    reply, such as the reply to stop."""
    if self.is__closed: return
    self.is__closed = True
    if self.socket is not None:
      try:
        self.socket.shutdown(socket.SHUT_RDWR)
      except OSError:
        pass
      self.socket.close()
    try:
      os.unlink(self.filepa_socket)
    except OSError:
      pass
    for thread in self.list_thread:
      if thread is not threading.current_thread(): thread.join(timeout=2)


# ----------------------------------------
# the client's side

def request(message ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  """Sends one message and returns the reply. Raises OSError when no server answers."""
  connection = socket.socket(socket.AF_UNIX ,socket.SOCK_STREAM)
  try:
    connection.connect(filepa_socket)
    connection.sendall((json.dumps(message) + "\n").encode())
    line = connection.makefile("rb").readline()
  finally:
    connection.close()
  if not line:
    raise OSError(errno.ECONNRESET ,"the server closed the connection without a reply")
  return json.loads(line)

def version(filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "version"} ,filepa_socket)

def status(filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "status"} ,filepa_socket)

def mount(store ,target ,owner ,uid_map ,gid_map ,storage ,continuity="new" ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({
    "command": "mount" ,"store": os.fsdecode(store) ,"target": os.fsdecode(target) ,"owner": list(owner)
    ,"uid_map": [list(x) for x in uid_map] ,"gid_map": [list(x) for x in gid_map] ,"storage": os.fsdecode(storage)
    ,"continuity": continuity
  } ,filepa_socket)

def storage_leaving(storage ,is__cancel=False ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "storage_leaving" ,"storage": os.fsdecode(storage) ,"cancel": bool(is__cancel)} ,filepa_socket)

def storage_gone(storage ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "storage_gone" ,"storage": os.fsdecode(storage)} ,filepa_socket)

def recover(storage ,id ,choice ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "recover" ,"storage": os.fsdecode(storage) ,"id": id ,"choice": choice} ,filepa_socket)

def unmount(target ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "unmount" ,"target": os.fsdecode(target)} ,filepa_socket)

def transfer(id ,operation ,source ,list_item ,destination ,path_destination ,collision="refuse" ,merge="skip" ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  message = {
    "command": "transfer" ,"id": id ,"operation": operation ,"source": os.fsdecode(source)
    ,"item": [os.fsdecode(i) for i in list_item] ,"destination": [os.fsdecode(destination) ,os.fsdecode(path_destination)]
    ,"collision": collision
  }
  if collision == "merge": message["merge"] = merge
  return request(message ,filepa_socket)

def cancel(id ,filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "cancel" ,"id": id} ,filepa_socket)

def stop(filepa_socket=FILEPA_SOCKET_DEFAULT):
  return request({"command": "stop"} ,filepa_socket)
