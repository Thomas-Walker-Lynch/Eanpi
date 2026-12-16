#!/usr/bin/env -S python3 -I -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox·StandIn - does file operations beneath a sandbox on a test's request,
under a temporary account, so the test sees an Eanpi mount as another
account would.

Started by the Sandbox interpreter, account__stand_in, under a temporary
account, with umask 022, given two descriptors: the sandbox, a directory,
and one end of a socket pair, whose other end the test holds. It needs no
privilege, and has none.

It reads requests from the socket and answers each. A request or an answer
is a CBOR map, sent as a 4 byte length, big endian, then the map. Every
path is relative to the sandbox, and is resolved with openat2 from the
sandbox's descriptor under RESOLVE_BENEATH | RESOLVE_NO_MAGICLINKS, so that
no path leaves the sandbox, through .. or a link; the last name of a path
is never followed through a link. A path into a mount in the sandbox
crosses into it, as the test means it to.

An answer is {"ok": true, ...} with the result, or {"errno": <name>} when
the operation failed, with the name of the error, such as "EACCES".

The requests, by "op":

  stat {path}               uid, gid, mode and size
  listdir {path}            names, sorted
  read {path}               data, the whole file
  write {path ,data}        creates the file, or truncates it, and writes data
  mkdir {path}              makes a directory, mode 0777 less the umask
  unlink {path}
  rename {path ,path_new}
  execute {path ,argv}      runs the file, beneath the sandbox, with argv and
                            an empty environment, in a child; status and
                            stdout, its output
  connect {path}            connects to a Unix socket; ok, or the errno
  hold {path ,map}          opens the file for reading and keeps it; with map
                            true, maps it into memory and closes the
                            descriptor; hold, a number naming it
  release {hold}            reads what is held, then closes or unmaps it; data
  start {request ,handler}  does request in a worker, a child process, so it
                            can wait on the mount while the test goes on;
                            with handler true, the worker catches SIGUSR1,
                            which then interrupts the call; worker, a number
  poll {worker}             running, true while the worker has not ended
  signal {worker ,signal}   sends SIGKILL or SIGUSR1 to a worker of its own
  wait {worker ,timeout}    waits for a worker to end, timeout seconds at
                            most; answer, the worker's answer, or signal, the
                            name of the signal that ended it

When its socket closes, it kills its workers and exits. It signals only its
own workers, which run under its own uid.

Usage: Sandbox·StandIn <sandbox descriptor> <socket descriptor>
"""

import sys ,os ,ctypes ,ctypes.util ,errno ,mmap ,signal ,socket ,struct ,select ,time

import cbor2

libc = ctypes.CDLL(ctypes.util.find_library("c") or None ,use_errno=True)
libc.syscall.restype = ctypes.c_long
SYS_openat2 = 437
RESOLVE_NO_MAGICLINKS ,RESOLVE_BENEATH = 0x02 ,0x08
FRAME_MAX = 16 << 20

class OpenHow(ctypes.Structure):
  _fields_ = [("flags" ,ctypes.c_uint64) ,("mode" ,ctypes.c_uint64) ,("resolve" ,ctypes.c_uint64)]

FD_SANDBOX = None


def openat2(path ,flags ,mode=0):
  "opens path beneath the sandbox; raises OSError"
  how = OpenHow(flags | os.O_CLOEXEC ,mode ,RESOLVE_BENEATH | RESOLVE_NO_MAGICLINKS)
  fd = libc.syscall(ctypes.c_long(SYS_openat2) ,ctypes.c_int(FD_SANDBOX) ,ctypes.c_char_p(os.fsencode(path))
                    ,ctypes.byref(how) ,ctypes.c_size_t(ctypes.sizeof(how)))
  if fd < 0:
    number = ctypes.get_errno()
    raise OSError(number ,os.strerror(number) ,path)
  return fd

def parent__open(path):
  "the directory holding path, opened beneath the sandbox, and the last name of path"
  head ,name = os.path.split(path.rstrip("/"))
  if name in ("" ,"." ,".."):
    raise OSError(errno.EINVAL ,"no name to act on" ,path)
  return openat2(head or "." ,os.O_PATH | os.O_DIRECTORY) ,name


# --------------------------------------------------------------------------------
# the operations

def op_stat(request):
  fd = openat2(request["path"] ,os.O_PATH | os.O_NOFOLLOW)
  try:
    st = os.fstat(fd)
  finally:
    os.close(fd)
  return {"uid": st.st_uid ,"gid": st.st_gid ,"mode": st.st_mode ,"size": st.st_size}

def op_listdir(request):
  fd = openat2(request["path"] ,os.O_RDONLY | os.O_DIRECTORY)
  try:
    return {"names": sorted(os.listdir(fd))}
  finally:
    os.close(fd)

def read_all(fd):
  list__part = []
  while True:
    part = os.read(fd ,1 << 16)
    if not part: return b"".join(list__part)
    list__part.append(part)

def op_read(request):
  fd = openat2(request["path"] ,os.O_RDONLY | os.O_NOFOLLOW)
  try:
    return {"data": read_all(fd)}
  finally:
    os.close(fd)

def op_write(request):
  fd_parent ,name = parent__open(request["path"])
  try:
    fd = os.open(name ,os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC ,0o666 ,dir_fd=fd_parent)
  finally:
    os.close(fd_parent)
  try:
    view = memoryview(request["data"])
    while view:
      view = view[os.write(fd ,view):]
  finally:
    os.close(fd)
  return {}

def op_mkdir(request):
  fd_parent ,name = parent__open(request["path"])
  try:
    os.mkdir(name ,0o777 ,dir_fd=fd_parent)
  finally:
    os.close(fd_parent)
  return {}

def op_unlink(request):
  fd_parent ,name = parent__open(request["path"])
  try:
    os.unlink(name ,dir_fd=fd_parent)
  finally:
    os.close(fd_parent)
  return {}

def op_rename(request):
  fd_old ,name_old = parent__open(request["path"])
  try:
    fd_new ,name_new = parent__open(request["path_new"])
    try:
      os.rename(name_old ,name_new ,src_dir_fd=fd_old ,dst_dir_fd=fd_new)
    finally:
      os.close(fd_new)
  finally:
    os.close(fd_old)
  return {}

def op_execute(request):
  fd = openat2(request["path"] ,os.O_PATH | os.O_NOFOLLOW)
  read ,write = os.pipe()
  pid = os.fork()
  if pid == 0:
    try:
      os.dup2(write ,1)
      os.execve(fd ,[str(a) for a in request["argv"]] ,{})
    finally:
      os._exit(127)
  os.close(write)
  os.close(fd)
  try:
    out = read_all(read)
  finally:
    os.close(read)
  _ ,status = os.waitpid(pid ,0)
  return {"status": os.waitstatus_to_exitcode(status) ,"stdout": out}

def op_connect(request):
  fd_parent ,name = parent__open(request["path"])
  try:
    with socket.socket(socket.AF_UNIX ,socket.SOCK_STREAM) as s:
      s.connect(f"/proc/self/fd/{fd_parent}/{name}")
  finally:
    os.close(fd_parent)
  return {}

DICT__HOLD = {}

def op_hold(request):
  fd = openat2(request["path"] ,os.O_RDONLY | os.O_NOFOLLOW)
  if request.get("map"):
    try:
      held = ("map" ,mmap.mmap(fd ,0 ,prot=mmap.PROT_READ))
    finally:
      os.close(fd)
  else:
    held = ("open" ,fd)
  number = len(DICT__HOLD) + 1
  DICT__HOLD[number] = held
  return {"hold": number}

def op_release(request):
  kind ,held = DICT__HOLD.pop(request["hold"])
  if kind == "map":
    data = held[:]
    held.close()
  else:
    try:
      data = read_all(held)
    finally:
      os.close(held)
  return {"data": data}

DICT__OPERATION = {
  "stat": op_stat ,"listdir": op_listdir ,"read": op_read ,"write": op_write ,"mkdir": op_mkdir
  ,"unlink": op_unlink ,"rename": op_rename ,"execute": op_execute ,"connect": op_connect
  ,"hold": op_hold ,"release": op_release
}

def answer__of(request):
  "the answer to an operation; an OSError is answered with its errno's name"
  try:
    function = DICT__OPERATION.get(request.get("op"))
    if function is None:
      return {"errno": "EINVAL" ,"message": f"no operation {request.get('op')!r}"}
    return {"ok": True ,**function(request)}
  except OSError as error:
    return {"errno": errno.errorcode.get(error.errno ,str(error.errno))}
  except (KeyError ,TypeError ,ValueError) as error:
    return {"errno": "EINVAL" ,"message": f"{type(error).__name__}: {error}"}


# --------------------------------------------------------------------------------
# workers

DICT__WORKER = {}   # number -> (pid ,read descriptor of its answer)

def op_start(request):
  read ,write = os.pipe()
  pid = os.fork()
  if pid == 0:
    try:
      os.close(read)
      if request.get("handler"):
        signal.signal(signal.SIGUSR1 ,lambda number ,frame: None)
        signal.siginterrupt(signal.SIGUSR1 ,True)
      data = cbor2.dumps(answer__of(request["request"]))
      view = memoryview(data)
      while view:
        view = view[os.write(write ,view):]
    finally:
      os._exit(0)
  os.close(write)
  number = len(DICT__WORKER) + 1
  DICT__WORKER[number] = (pid ,read)
  return {"worker": number}

DICT__STATUS = {}   # number -> wait status, of a worker already reaped

def reap(number ,is__block=False ,timeout=30):
  "the wait status of a worker once it has ended, else None"
  if number in DICT__STATUS: return DICT__STATUS[number]
  pid ,_ = DICT__WORKER[number]
  end = time.monotonic() + timeout
  while True:
    done ,status = os.waitpid(pid ,os.WNOHANG)
    if done == pid:
      DICT__STATUS[number] = status
      return status
    if not is__block or time.monotonic() > end: return None
    time.sleep(0.02)

def op_poll(request):
  return {"running": reap(request["worker"]) is None}

def op_signal(request):
  number = {"SIGKILL": signal.SIGKILL ,"SIGUSR1": signal.SIGUSR1}[request["signal"]]
  if reap(request["worker"]) is None:
    os.kill(DICT__WORKER[request["worker"]][0] ,number)
  return {}

def op_wait(request):
  status = reap(request["worker"] ,True ,float(request.get("timeout" ,30)))
  if status is None:
    raise OSError(errno.ETIMEDOUT ,"the worker has not ended")
  pid ,read = DICT__WORKER.pop(request["worker"])
  DICT__STATUS.pop(request["worker"])
  data = read_all(read)
  os.close(read)
  if os.WIFSIGNALED(status):
    return {"signal": signal.Signals(os.WTERMSIG(status)).name}
  return {"answer": cbor2.loads(data) if data else None}

DICT__WORKER_OPERATION = {"start": op_start ,"poll": op_poll ,"signal": op_signal ,"wait": op_wait}


# --------------------------------------------------------------------------------
# the socket

def frame__read(sock):
  head = b""
  while len(head) < 4:
    part = sock.recv(4 - len(head))
    if not part: return None
    head += part
  (length ,) = struct.unpack(">I" ,head)
  if length > FRAME_MAX: return None
  body = b""
  while len(body) < length:
    part = sock.recv(min(1 << 16 ,length - len(body)))
    if not part: return None
    body += part
  return cbor2.loads(body)

def frame__write(sock ,value):
  data = cbor2.dumps(value)
  sock.sendall(struct.pack(">I" ,len(data)) + data)

def serve(sock):
  while True:
    request = frame__read(sock)
    if request is None: return
    if not isinstance(request ,dict):
      frame__write(sock ,{"errno": "EINVAL"})
      continue
    function = DICT__WORKER_OPERATION.get(request.get("op"))
    if function is None:
      frame__write(sock ,answer__of(request))
      continue
    try:
      frame__write(sock ,{"ok": True ,**function(request)})
    except (KeyError ,TypeError ,ValueError) as error:
      frame__write(sock ,{"errno": "EINVAL" ,"message": f"{type(error).__name__}: {error}"})
    except OSError as error:
      frame__write(sock ,{"errno": errno.errorcode.get(error.errno ,str(error.errno))})

def main(argv):
  global FD_SANDBOX
  if len(argv) != 2:
    print(__doc__.strip() ,file=sys.stderr)
    return 2
  FD_SANDBOX = int(argv[0])
  sock = socket.socket(fileno=int(argv[1]))
  try:
    serve(sock)
  except (OSError ,ValueError ,cbor2.CBORDecodeError):
    pass
  finally:
    for number ,(pid ,_) in list(DICT__WORKER.items()):
      if number not in DICT__STATUS:
        try:
          os.kill(pid ,signal.SIGKILL)
        except ProcessLookupError:
          pass
  return 0

if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
