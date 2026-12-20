# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Plan

Deciding what a transfer will do. Under the wide hold, make walks each item
of the group and the destination, without following any link, and returns a
Plan: the closure, the checks that refuse the transfer, and the placements
that carry it out.

A placement is one entry, with everything below it, put at one place in the
destination: free, where the destination had no entry of that name, or
replacing the entry there. A merge descends into each directory both sides
have, and places entry by entry within it. Each placement carries the mode
every entry in it is to have: its own, or that of the entry of its own kind
it takes the place of at the same depth, with the setuid bit cleared, and
the setgid bit cleared on a file.

Paths are bytes, relative to a store's root. Keys are (device ,inode).

What the plan reads from the system, each entry's stat and statx, the free
space of the destination, and whether the two stores share a file system,
it reads through an Observe, a test argument of make: a test gives one that
changes chosen values, to set up what an account cannot, such as an entry of
another owner, a mount point, the immutable attribute or a full file system.

Besides the checks that refuse it, the plan makes sanity checks, which warn
and do not refuse: an entry of the group whose time or name looks damaged, as
a copy from a phone or another system can leave one. The transfer carries
such an entry as it is, and the warning names it, so a person can repair it.
"""

import os ,stat ,errno ,re ,pwd ,time

import Kernel
import Store

OPERATION = ("copy" ,"move")
COLLISION = ("refuse" ,"replace" ,"rename" ,"merge")
MERGE = ("update" ,"clobber" ,"skip" ,"rename")
PATTERN_ID = re.compile(r"\A[A-Za-z0-9._-]+\Z")

REASON = (
  "attached" ,"not_found" ,"ownership" ,"permission" ,"link_outside" ,"special_file"
  ,"mount_point" ,"immutable" ,"collision" ,"space" ,"into_itself"
)

# the sanity checks, which warn and do not refuse
WARNING = ("time_future" ,"time_early" ,"name_encoding" ,"name_control")
# a modification time later than now by more than this is in the future
NS__TIME_FUTURE_MARGIN = 24 * 3600 * 1_000_000_000
# a modification time before 1980-01-01 is early: the start of the FAT file
# system's clock, earlier than any file a phone or a camera makes, and near
# the zero a time takes when a copy did not keep it or a clock was not set
NS__TIME_EARLIEST = 315_532_800 * 1_000_000_000

PERMISSION_READ = 4
PERMISSION_WRITE = 2
PERMISSION_SEARCH = 1


class Observe:
  """The plan's view of the system: each call as the system answers it. A
  test gives a subclass that answers otherwise for chosen paths."""

  def stat(self ,fd_parent ,name ,path):
    """The stat of name in fd_parent, not following a link; path is its path
    in its store."""
    return os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)

  def statx(self ,fd_parent ,name ,path):
    """The statx of name in fd_parent, for its mount id and attributes."""
    return Kernel.statx(fd_parent ,name)

  def stat_directory(self ,fd_root ,path):
    """The stat of the directory at path in the store whose root is fd_root;
    b"" is the root."""
    if not path: return os.stat(fd_root)
    fd = Store.path__resolve(fd_root ,path ,os.O_PATH | os.O_DIRECTORY)
    try:
      return os.stat(fd)
    finally:
      os.close(fd)

  def statvfs(self ,fd ,path):
    """The statvfs of the file system holding the directory fd, at path."""
    return os.statvfs(fd)

  def time_now_ns(self):
    """The time now, in nanoseconds, that the sanity check of a file's time
    compares with."""
    return time.time_ns()

  def process(self ,tid ,uid):
    """Words naming the process the thread tid belongs to, for a refusal:
    its program, its pid, the thread when it is not the main one, and the
    account it runs under."""
    return process__text(tid ,uid)

  def is__same_filesystem(self ,mount_source ,mount_destination):
    """True when the two stores are reached through one mount of one file
    system, so a rename between them works."""
    return mount_source.mnt_id_store == mount_destination.mnt_id_store

OBSERVE = Observe()


def proc__read(path):
  "the text of a file under /proc, stripped; None when it cannot be read, as when the process has ended"
  try:
    with open(path ,"rb") as file:
      return file.read().decode("utf-8" ,"replace").strip()
  except OSError:
    return None

def process__text(tid ,uid ,dirpa_proc="/proc"):
  """
  The process a FUSE request came from, in words: nautilus, pid 4321,
  thread 4325 (pool-spawner), under Thomas·developer (uid 2008). The kernel
  gives a request the id of the thread that made it; the thread's status
  names its thread group, the process, whose comm is the program's name.
  A thread's own comm is shown only when it differs from the program's. The
  process can have ended between the handle's opening and this reading.
  """
  try:
    account = f"{pwd.getpwuid(uid).pw_name} (uid {uid})"
  except KeyError:
    account = f"uid {uid}"
  status = proc__read(f"{dirpa_proc}/{tid}/status")
  if status is None:
    return f"a process now ended, thread {tid}, under {account}"
  tgid = tid
  for line in status.splitlines():
    if line.startswith("Tgid:"):
      tgid = int(line.split()[1]); break
  program = proc__read(f"{dirpa_proc}/{tgid}/comm") or "an unnamed program"
  text = f"{program}, pid {tgid}"
  if tgid != tid:
    thread = proc__read(f"{dirpa_proc}/{tid}/comm")
    text += f", thread {tid}" + (f" ({thread})" if thread and thread != program else "")
  return f"{text}, under {account}"


class Request:
  """What a transfer is given."""

  def __init__(self ,id ,operation ,source ,list_item ,destination ,path_destination ,collision="refuse" ,merge="skip"):
    if not isinstance(id ,str) or not PATTERN_ID.match(id) or id in ("." ,".."):
      raise ValueError(f"a transfer id is letters, digits, '.', '_' and '-': {id!r}")
    if operation not in OPERATION: raise ValueError(f"operation is copy or move: {operation!r}")
    if collision not in COLLISION: raise ValueError(f"collision is one of {', '.join(COLLISION)}: {collision!r}")
    if merge not in MERGE: raise ValueError(f"merge is one of {', '.join(MERGE)}: {merge!r}")
    if not list_item: raise ValueError("a transfer is given at least one item")
    self.id = id
    self.operation = operation
    self.source = os.path.abspath(os.fsencode(source))
    self.list_item = [os.fsencode(i) for i in list_item]
    self.destination = os.path.abspath(os.fsencode(destination))
    self.path_destination = os.fsencode(path_destination)
    self.collision = collision
    self.merge = merge

  def record(self):
    return {
      "id": self.id ,"operation": self.operation ,"source": os.fsdecode(self.source)
      ,"item": [os.fsdecode(i) for i in self.list_item] ,"destination": os.fsdecode(self.destination)
      ,"path_destination": os.fsdecode(self.path_destination) ,"collision": self.collision ,"merge": self.merge
    }

  @staticmethod
  def from_record(r):
    return Request(r["id"] ,r["operation"] ,r["source"] ,r["item"] ,r["destination"] ,r["path_destination"] ,r["collision"] ,r["merge"])


def time__text(ns):
  """A time in nanoseconds as a person reads it, in UTC: the date and time,
  or a count of seconds when the date is past what the C library can give."""
  second = ns // 1_000_000_000
  try:
    return time.strftime("UTC %Y-%m-%d %H:%M:%S" ,time.gmtime(second))
  except (OverflowError ,OSError ,ValueError):
    return f"{second} seconds from UTC 1970-01-01"

class Caution:
  """A sanity check's warning on an entry: reason, one of WARNING, and a
  detail for a person. It does not refuse the transfer."""
  def __init__(self ,reason ,entry ,detail=""):
    self.reason = reason
    self.entry = entry
    self.detail = detail

  def record(self):
    return {"reason": self.reason ,"entry": os.fsdecode(self.entry) ,"detail": self.detail}

def name__caution_list(path):
  """The warnings on the last name of path: not UTF-8, or holding a control
  character, as (reason ,detail) pairs."""
  name = path.rsplit(b"/" ,1)[-1]
  result = []
  try:
    name.decode("utf-8")
  except UnicodeDecodeError:
    result.append(("name_encoding" ,f"the name is not UTF-8: {name!r}"))
  if any(b < 0x20 or b == 0x7f for b in name):
    result.append(("name_control" ,f"the name holds a control character: {name!r}"))
  return result

def time__caution(ns ,ns_now):
  """The warning on a modification time, as (reason ,detail), or None."""
  if ns > ns_now + NS__TIME_FUTURE_MARGIN:
    return ("time_future" ,f"modified {time__text(ns)}, in the future")
  if ns < NS__TIME_EARLIEST:
    return ("time_early" ,f"modified {time__text(ns)}, before 1980: a time a copy did not keep, or a clock not set")
  return None


class Refusal:
  def __init__(self ,reason ,entry ,detail=""):
    self.reason = reason
    self.entry = entry
    self.detail = detail

  def record(self):
    return {"reason": self.reason ,"entry": os.fsdecode(self.entry) ,"detail": self.detail}


class Entry:
  """One entry met in a walk: its path in its store, its stat and statx."""
  def __init__(self ,path ,st ,sx):
    self.path = path
    self.st = st
    self.sx = sx
    self.key = (st.st_dev ,st.st_ino)

  def kind(self):
    return stat.S_IFMT(self.st.st_mode)


class Fact:
  """What the plan records of an entry, for recovery to check the disk by,
  and for an undo to give a moved entry back its owner and mode: its key,
  kind, size, modification time, owner, group and mode. The change time is
  not kept: the transfer's own renames and changes of owner set it."""
  def __init__(self ,side ,path ,dev ,ino ,kind ,size ,mtime_ns ,uid ,gid ,mode):
    self.side = side
    self.path = path
    self.key = (dev ,ino)
    self.kind = kind
    self.size = size
    self.mtime_ns = mtime_ns
    self.uid = uid
    self.gid = gid
    self.mode = mode

def fact__of(side ,e):
  st = e.st
  return Fact(side ,e.path ,st.st_dev ,st.st_ino ,stat.S_IFMT(st.st_mode) ,st.st_size ,st.st_mtime_ns ,st.st_uid ,st.st_gid ,st.st_mode)


class Placement:

  def __init__(self ,index ,source ,destination ,kind ,key_source ,is__replace=False ,key_replaced=None ,dict_mode=None):
    self.index = index
    self.source = source
    self.destination = destination
    self.kind = kind
    self.key_source = tuple(key_source)
    self.is__replace = is__replace
    self.key_replaced = tuple(key_replaced) if key_replaced is not None else None
    self.dict_mode = dict_mode if dict_mode is not None else {}

  def name__stage(self):
    return str(self.index).encode()

  def record(self):
    return {
      "index": self.index ,"source": os.fsdecode(self.source) ,"destination": os.fsdecode(self.destination)
      ,"kind": self.kind ,"key_source": list(self.key_source) ,"replace": self.is__replace
      ,"key_replaced": list(self.key_replaced) if self.key_replaced else None
      ,"mode": {os.fsdecode(k): v for k ,v in self.dict_mode.items()}
    }

  @staticmethod
  def from_record(r):
    return Placement(
      r["index"] ,os.fsencode(r["source"]) ,os.fsencode(r["destination"]) ,r["kind"] ,r["key_source"]
      ,r["replace"] ,r["key_replaced"] ,{os.fsencode(k): v for k ,v in r["mode"].items()}
    )


class Plan:

  def __init__(self ,request):
    self.request = request
    self.store_source = b""
    self.store_destination = b""
    self.owner = (0 ,0)
    self.is__same_filesystem = False
    self.list_placement = []
    self.list_same = []                 # source links the destination already has: deleted by a move
    self.list_directory_merged = []     # source directories merged entry by entry: removed by a move when empty
    self.list_skipped = []              # source entries a merge left
    self.list_dropped = []              # items below another item
    self.list_link = []                 # (destination path ,text ,why) of links reported
    self.list_bit = []                  # (destination path ,bit) of bits cleared
    self.list_refusal = []
    self.list_caution = []              # the sanity checks' warnings, which do not refuse
    self.list_entry_source = []         # (path ,key) of the closure in the source store
    self.list_entry_destination = []    # (path ,key) of the closure in the destination store
    self.list_fact = []                 # a Fact for each entry of the closure, on both sides
    self.set_key_hold = set()
    self.space_needed = 0
    self.inode_needed = 0

  def is__refused(self):
    return bool(self.list_refusal)

  def record(self):
    """The plan as the journal keeps it."""
    def path_key(list_pair): return [[os.fsdecode(p) ,list(k)] for p ,k in list_pair]
    return {
      "request": self.request.record()
      ,"store_source": os.fsdecode(self.store_source)
      ,"store_destination": os.fsdecode(self.store_destination)
      ,"owner": list(self.owner)
      ,"same_filesystem": self.is__same_filesystem
      ,"placement": [p.record() for p in self.list_placement]
      ,"same": [os.fsdecode(p) for p in self.list_same]
      ,"directory_merged": [os.fsdecode(p) for p in self.list_directory_merged]
      ,"entry_source": path_key(self.list_entry_source)
      ,"entry_destination": path_key(self.list_entry_destination)
    }

  @staticmethod
  def from_record(r):
    plan = Plan(Request.from_record(r["request"]))
    plan.store_source = os.fsencode(r["store_source"])
    plan.store_destination = os.fsencode(r["store_destination"])
    plan.owner = tuple(r["owner"])
    plan.is__same_filesystem = r["same_filesystem"]
    plan.list_placement = [Placement.from_record(p) for p in r["placement"]]
    plan.list_same = [os.fsencode(p) for p in r["same"]]
    plan.list_directory_merged = [os.fsencode(p) for p in r["directory_merged"]]
    plan.list_entry_source = [(os.fsencode(p) ,tuple(k)) for p ,k in r["entry_source"]]
    plan.list_entry_destination = [(os.fsencode(p) ,tuple(k)) for p ,k in r["entry_destination"]]
    return plan


# ----------------------------------------
# helpers

def path__join(a ,b):
  if not a: return b
  if not b: return a
  return a + b"/" + b

def path__is_below(path ,ancestor):
  """Whether path is ancestor or below it."""
  return path == ancestor or path.startswith(ancestor + b"/")

def kind__name(mode):
  if stat.S_ISDIR(mode): return "directory"
  if stat.S_ISLNK(mode): return "link"
  return "file"

def name__split_extension(name):
  """(stem ,extension): the extension is the last '.' and what follows it; a
  name with no '.' after its first character has none."""
  at = name.rfind(b".")
  if at <= 0: return name ,b""
  return name[:at] ,name[at:]

def name__free(fd_directory ,name ,set_taken):
  """The next free name of the form '<stem> (<n>)<extension>', counting from 1."""
  stem ,extension = name__split_extension(name)
  n = 1
  while True:
    candidate = stem + b" (" + str(n).encode() + b")" + extension
    if candidate not in set_taken and not entry__exists(fd_directory ,candidate): return candidate
    n += 1

def entry__exists(fd_directory ,name):
  try:
    os.stat(name ,dir_fd=fd_directory ,follow_symlinks=False)
    return True
  except FileNotFoundError:
    return False

def tree__walk(fd_parent ,name ,path ,mnt_id ,dev ,list_entry ,observe=OBSERVE):
  """Appends each entry from name down, in sorted order, not following any
  link and not descending into a mount point."""
  st = observe.stat(fd_parent ,name ,path)
  sx = observe.statx(fd_parent ,name ,path)
  entry = Entry(path ,st ,sx)
  list_entry.append(entry)
  if not stat.S_ISDIR(st.st_mode) or sx.mnt_id != mnt_id or st.st_dev != dev: return
  fd = Store.directory__open_child(fd_parent ,name)
  try:
    for child in sorted(os.fsencode(n) for n in os.listdir(fd)):
      tree__walk(fd ,child ,path + b"/" + child ,mnt_id ,dev ,list_entry ,observe)
  finally:
    os.close(fd)

def is__mount_point(entry ,mount):
  return entry.sx.mnt_id != mount.mnt_id_store or entry.st.st_dev != mount.dev_store


# ----------------------------------------
# making the plan

class Maker:
  """The state of one plan's making."""

  def __init__(self ,mount_source ,mount_destination ,request ,dict_attached ,observe=OBSERVE):
    self.source = mount_source
    self.destination = mount_destination
    self.request = request
    self.dict_attached = dict_attached
    self.observe = observe
    self.ns_now = observe.time_now_ns()
    self.plan = Plan(request)
    self.plan.store_source = mount_source.store
    self.plan.store_destination = mount_destination.store
    self.plan.owner = mount_destination.owner
    self.plan.is__same_filesystem = observe.is__same_filesystem(mount_source ,mount_destination)
    self.dict_taken = {}       # destination directory path -> names given in this plan
    self.dict_entry_source = {}       # path -> Entry, in walk order
    self.list_path_source = []        # the source paths in walk order: a subtree follows its root
    self.dict_index_source = {}
    self.dict_entry_destination = {}  # path -> Entry, in walk order

  def refuse(self ,reason ,entry ,detail=""):
    self.plan.list_refusal.append(Refusal(reason ,entry ,detail))

  def caution(self ,reason ,entry ,detail=""):
    self.plan.list_caution.append(Caution(reason ,entry ,detail))

  def sanity__check(self ,e):
    """Warns of an entry of the group whose time or name looks damaged."""
    for reason ,detail in name__caution_list(e.path):
      self.caution(reason ,e.path ,detail)
    found = time__caution(e.st.st_mtime_ns ,self.ns_now)
    if found is not None: self.caution(found[0] ,e.path ,found[1])

  # the source side

  def source__walk(self ,fd_parent ,name ,path):
    list_entry = []
    tree__walk(fd_parent ,name ,path ,self.source.mnt_id_store ,self.source.dev_store ,list_entry ,self.observe)
    for e in list_entry:
      self.dict_entry_source[e.path] = e
      self.dict_index_source[e.path] = len(self.list_path_source)
      self.list_path_source.append(e.path)
      self.plan.list_entry_source.append((e.path ,e.key))
      self.plan.list_fact.append(fact__of("source" ,e))
      mode = e.st.st_mode
      if e.st.st_uid != self.source.owner[0]:
        self.refuse("ownership" ,e.path ,f"owned by inside uid {e.st.st_uid}, not {self.source.owner[0]}")
      if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        self.refuse("special_file" ,e.path ,kind__special(mode))
      if is__mount_point(e ,self.source):
        self.refuse("mount_point" ,e.path)
      if e.sx.is__immutable() or e.sx.is__append_only():
        self.refuse("immutable" ,e.path ,"immutable" if e.sx.is__immutable() else "append-only")
      self.sanity__check(e)
    return list_entry

  def link__check(self):
    """A file of the closure with names outside it refuses the transfer."""
    count = {}
    first = {}
    for path ,e in self.dict_entry_source.items():
      if stat.S_ISDIR(e.st.st_mode): continue
      count[e.key] = count.get(e.key ,0) + 1
      first.setdefault(e.key ,e)
    for key ,n in count.items():
      e = first[key]
      if e.st.st_nlink > n:
        self.refuse("link_outside" ,e.path ,f"{e.st.st_nlink} names, {n} in the group")

  # the destination side

  def destination__walk(self ,fd_parent ,name ,path):
    list_entry = []
    tree__walk(fd_parent ,name ,path ,self.destination.mnt_id_store ,self.destination.dev_store ,list_entry ,self.observe)
    for e in list_entry:
      self.dict_entry_destination[e.path] = e
      self.plan.list_entry_destination.append((e.path ,e.key))
      self.plan.list_fact.append(fact__of("destination" ,e))
      if is__mount_point(e ,self.destination): self.refuse("mount_point" ,e.path)
      if e.sx.is__immutable() or e.sx.is__append_only():
        self.refuse("immutable" ,e.path ,"immutable" if e.sx.is__immutable() else "append-only")
    return list_entry

  def source__subtree(self ,path):
    """The source entries from path down, in walk order."""
    result = []
    for p in self.list_path_source[self.dict_index_source[path]:]:
      if not path__is_below(p ,path): break
      result.append(self.dict_entry_source[p])
    return result

  def destination__entry_list(self ,path):
    """The destination closure's entries from path down, in walk order."""
    return [e for p ,e in self.dict_entry_destination.items() if path__is_below(p ,path)]

  def name__take(self ,directory ,name):
    self.dict_taken.setdefault(directory ,set()).add(name)

  def placement__add(self ,source_path ,destination_path ,replaced_list=None):
    """A placement of the source entry at source_path, at destination_path;
    replaced_list is the walk of the entry it replaces, or None."""
    entry_root = self.dict_entry_source[source_path]
    dict_replaced = {}
    if replaced_list:
      root = replaced_list[0].path
      for e in replaced_list:
        dict_replaced[e.path[len(root) + 1:] if e.path != root else b""] = e
    dict_mode = {}
    for e in self.source__subtree(source_path):
      path = e.path
      relative = path[len(source_path) + 1:] if path != source_path else b""
      if stat.S_ISLNK(e.st.st_mode): continue
      mode = stat.S_IMODE(e.st.st_mode)
      replaced = dict_replaced.get(relative)
      if replaced is not None and stat.S_IFMT(replaced.st.st_mode) == stat.S_IFMT(e.st.st_mode):
        mode = stat.S_IMODE(replaced.st.st_mode)
      at = path__join(destination_path ,relative)
      if mode & stat.S_ISUID:
        self.plan.list_bit.append((at ,"setuid"))
        mode &= ~stat.S_ISUID
      if mode & stat.S_ISGID and not stat.S_ISDIR(e.st.st_mode):
        self.plan.list_bit.append((at ,"setgid"))
        mode &= ~stat.S_ISGID
      dict_mode[relative] = mode
    key_replaced = replaced_list[0].key if replaced_list else None
    placement = Placement(
      len(self.plan.list_placement) ,source_path ,destination_path ,kind__name(entry_root.st.st_mode)
      ,entry_root.key ,replaced_list is not None ,key_replaced ,dict_mode
    )
    self.plan.list_placement.append(placement)
    return placement

  def merge__plan(self ,fd_source_directory ,source_path ,fd_destination_directory ,destination_path ,name):
    """Plans the source entry source_path against the destination entry name
    in fd_destination_directory, which exists, under a merge."""
    source_entry = self.dict_entry_source[source_path]
    st_destination = os.stat(name ,dir_fd=fd_destination_directory ,follow_symlinks=False)
    at = path__join(destination_path ,name)
    both_directory = stat.S_ISDIR(source_entry.st.st_mode) and stat.S_ISDIR(st_destination.st_mode)
    if both_directory:
      self.plan.list_directory_merged.append(source_path)
      fd_source = Store.directory__open_child(fd_source_directory ,os.path.basename(source_path))
      fd_destination = Store.directory__open_child(fd_destination_directory ,name)
      try:
        for child in sorted(os.fsencode(n) for n in os.listdir(fd_source)):
          child_path = source_path + b"/" + child
          if entry__exists(fd_destination ,child):
            self.merge__plan(fd_source ,child_path ,fd_destination ,at ,child)
          else:
            self.name__take(at ,child)
            self.placement__add(child_path ,path__join(at ,child))
      finally:
        os.close(fd_source)
        os.close(fd_destination)
      return
    if stat.S_ISLNK(source_entry.st.st_mode) and stat.S_ISLNK(st_destination.st_mode):
      text_source = os.readlink(os.path.basename(source_path) ,dir_fd=fd_source_directory)
      if text_source == os.readlink(name ,dir_fd=fd_destination_directory):
        self.plan.list_same.append(source_path)
        return
    choice = self.request.merge
    if choice == "update":
      choice = "clobber" if source_entry.st.st_mtime_ns > st_destination.st_mtime_ns else "skip"
    if choice == "skip":
      self.plan.list_skipped.append(source_path)
      return
    if choice == "rename":
      free = name__free(fd_destination_directory ,name ,self.dict_taken.get(destination_path ,set()))
      self.name__take(destination_path ,free)
      self.placement__add(source_path ,path__join(destination_path ,free))
      return
    self.placement__add(source_path ,at ,self.destination__entry_list(at))


def kind__special(mode):
  if stat.S_ISFIFO(mode): return "named pipe"
  if stat.S_ISSOCK(mode): return "socket"
  return "device node"


def make(mount_source ,mount_destination ,request ,dict_attached=None ,observe=None):
  """The Plan of request, from the source and destination mounts' stores.
  dict_attached maps the key of each entry with a handle open on it to a
  list of (mount point ,thread id ,uid) that opened it. observe, a test
  argument, is the Observe the plan reads the system through."""
  m = Maker(mount_source ,mount_destination ,request ,dict_attached or {} ,observe or OBSERVE)
  plan = m.plan
  list_fd = []
  try:
    # the items: normal, and none below another
    list_item = []
    for item in request.list_item:
      list_item.append(Store.path__normal(item))
    list_kept = []
    for item in list_item:
      if not item:
        raise OSError(errno.EINVAL ,"the store's root is not an item")
      if any(path__is_below(item ,other) and item != other for other in list_item) or item in list_kept:
        plan.list_dropped.append(item)
      else:
        list_kept.append(item)
    # the destination directory
    try:
      fd_destination = Store.path__resolve(mount_destination.fd_root ,request.path_destination ,os.O_PATH | os.O_DIRECTORY)
      list_fd.append(fd_destination)
    except OSError as e:
      m.refuse("not_found" ,request.path_destination ,f"destination directory: {e.strerror}")
      fd_destination = None
    path_destination = Store.path__normal(request.path_destination)
    if fd_destination is not None:
      st = os.stat(fd_destination)
      plan.set_key_hold.add((st.st_dev ,st.st_ino))
    # each item: where it is, and its tree
    list_found = []
    for item in list_kept:
      try:
        fd_parent ,name = Store.parent__resolve(mount_source.fd_root ,item)
        list_fd.append(fd_parent)
        os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
      except OSError as e:
        m.refuse("not_found" ,item ,e.strerror or "")
        continue
      st_parent = os.stat(fd_parent)
      plan.set_key_hold.add((st_parent.st_dev ,st_parent.st_ino))
      m.source__walk(fd_parent ,name ,item)
      list_found.append((item ,fd_parent ,name))
    m.link__check()
    # a destination inside the group
    if fd_destination is not None and mount_source is mount_destination:
      for item ,fd_parent ,name in list_found:
        if path__is_below(path_destination ,item):
          m.refuse("into_itself" ,item ,f"the destination {os.fsdecode(path_destination) or '.'} is the item or below it")
    # two items of one name
    if request.collision != "rename":
      dict_name = {}
      for item ,fd_parent ,name in list_found:
        dict_name.setdefault(name ,[]).append(item)
      for name ,list_same_name in dict_name.items():
        if len(list_same_name) > 1:
          for item in list_same_name:
            m.refuse("collision" ,item ,f"two items of the group are named {os.fsdecode(name)}")
    # the destination: each item's place
    if fd_destination is not None and not plan.list_refusal:
      for item ,fd_parent ,name in list_found:
        at = path__join(path_destination ,name)
        exists = entry__exists(fd_destination ,name) or name in m.dict_taken.get(path_destination ,set())
        if not exists:
          m.name__take(path_destination ,name)
          m.placement__add(item ,at)
          continue
        if request.collision == "refuse":
          m.refuse("collision" ,at ,"exists at the destination")
          continue
        if request.collision == "rename":
          free = name__free(fd_destination ,name ,m.dict_taken.get(path_destination ,set()))
          m.name__take(path_destination ,free)
          m.placement__add(item ,path__join(path_destination ,free))
          continue
        # replace and merge: the entry there, and everything below it, is in the closure
        m.destination__walk(fd_destination ,name ,at)
        if request.collision == "replace":
          m.placement__add(item ,at ,m.destination__entry_list(at))
        else:
          m.merge__plan(fd_parent ,item ,fd_destination ,path_destination ,name)
      for path ,key in plan.list_entry_destination:
        plan.set_key_hold.add(key)
    # attached, on either side
    for path ,key in plan.list_entry_source + plan.list_entry_destination:
      for target ,pid ,uid in m.dict_attached.get(key ,()):
        m.refuse("attached" ,path ,f"by {m.observe.process(pid ,uid)}, through {os.fsdecode(target)}")
    for path ,key in plan.list_entry_source:
      plan.set_key_hold.add(key)
    # each side's rights
    if fd_destination is not None:
      permission__check(m ,list_found ,path_destination)
    # links carried
    link__report(m)
    # space
    if request.operation == "copy" or not plan.is__same_filesystem:
      space__check(m ,fd_destination)
  finally:
    for fd in list_fd:
      os.close(fd)
  return plan


def link__report(m):
  """Each link placed whose text is absolute, or relative and leading
  outside the group, read from its place in the group."""
  list_root = [p.source for p in m.plan.list_placement]
  for placement in m.plan.list_placement:
    for e in m.source__subtree(placement.source):
      path = e.path
      if not stat.S_ISLNK(e.st.st_mode): continue
      fd_parent ,name = Store.parent__resolve(m.source.fd_root ,path)
      try:
        text = os.readlink(name ,dir_fd=fd_parent)
      finally:
        os.close(fd_parent)
      relative = path[len(placement.source) + 1:] if path != placement.source else b""
      at = path__join(placement.destination ,relative)
      if text.startswith(b"/"):
        m.plan.list_link.append((at ,text ,"absolute"))
        continue
      lead = os.path.normpath(os.path.join(os.path.dirname(path) ,text))
      if lead.startswith(b"..") or not any(path__is_below(lead ,root) for root in list_root):
        m.plan.list_link.append((at ,text ,"outside"))

def space__check(m ,fd_destination):
  if fd_destination is None: return
  seen = set()
  space = 0
  inode = 0
  for path ,e in m.dict_entry_source.items():
    if e.key in seen: continue
    seen.add(e.key)
    inode += 1
    space += e.st.st_blocks * 512
  m.plan.space_needed = space
  m.plan.inode_needed = inode
  s = m.observe.statvfs(fd_destination ,m.request.path_destination)
  free = s.f_bavail * s.f_frsize
  if space > free or (s.f_files and inode > s.f_favail):
    m.refuse("space" ,m.request.path_destination ,f"needs {space} bytes and {inode} inodes; {free} bytes and {s.f_favail} inodes are free")


# ----------------------------------------
# each side's rights

def path__parent(path):
  """The path of the directory holding path; b"" is the store's root."""
  return path.rsplit(b"/" ,1)[0] if b"/" in path else b""

def list__directory_above(path):
  """The directories from the store's root down to the one holding path."""
  list_path = [b""]
  part_list = path.split(b"/")[:-1]
  for i in range(len(part_list)):
    list_path.append(b"/".join(part_list[:i + 1]))
  return list_path

def is__permitted(st ,owner ,want):
  """True when an account with inside uid and gid owner could do want, a sum
  of PERMISSION_READ, _WRITE and _SEARCH, to the entry st, by its mode bits,
  as the kernel decides for an account without capabilities. Root may do
  everything."""
  uid ,gid = owner
  if uid == 0: return True
  if st.st_uid == uid:
    bit = (st.st_mode >> 6) & 7
  elif st.st_gid == gid:
    bit = (st.st_mode >> 3) & 7
  else:
    bit = st.st_mode & 7
  return bit & want == want

def want__name(want):
  return " and ".join(n for n ,b in (("read" ,PERMISSION_READ) ,("write" ,PERMISSION_WRITE) ,("search" ,PERMISSION_SEARCH)) if want & b)

def is__sticky_kept(st_directory ,st_entry ,owner):
  """True when the sticky bit of a directory keeps an account from removing
  or renaming the entry: the account owns neither."""
  if not st_directory.st_mode & stat.S_ISVTX: return False
  return owner[0] != 0 and owner[0] != st_entry.st_uid and owner[0] != st_directory.st_uid

def permission__check(m ,list_found ,path_destination):
  """Refuses what each side's account could not have done itself: the source
  read with the source account's rights, the destination written with the
  destination account's. The transfer works on the stores past the kernel's
  default_permissions, so it makes the kernel's checks here."""
  request = m.request
  owner_source = tuple(m.source.owner)
  owner_destination = tuple(m.destination.owner)
  seen = set()
  def refuse(path ,want ,side):
    if (path ,side) in seen: return
    seen.add((path ,side))
    m.refuse("permission" ,path ,f"the {side} account lacks {want__name(want)}")
  def directory__check(fd_root ,path ,owner ,want ,side):
    try:
      st = m.observe.stat_directory(fd_root ,path)
    except OSError:
      return None
    if not is__permitted(st ,owner ,want): refuse(path ,want ,side)
    return st
  # the source: search down to each item, read the closure
  for item ,fd_parent ,name in list_found:
    for path in list__directory_above(item):
      directory__check(m.source.fd_root ,path ,owner_source ,PERMISSION_SEARCH ,"source")
  for path ,e in m.dict_entry_source.items():
    if stat.S_ISDIR(e.st.st_mode):
      want = PERMISSION_READ | PERMISSION_SEARCH
      if request.operation == "move" and not m.plan.is__same_filesystem:
        want |= PERMISSION_WRITE
    elif stat.S_ISLNK(e.st.st_mode):
      continue
    else:
      want = PERMISSION_READ
    if not is__permitted(e.st ,owner_source ,want): refuse(path ,want ,"source")
  # a move takes each item from its directory
  if request.operation == "move":
    for item ,fd_parent ,name in list_found:
      parent = path__parent(item)
      st_parent = directory__check(m.source.fd_root ,parent ,owner_source ,PERMISSION_WRITE | PERMISSION_SEARCH ,"source")
      e = m.dict_entry_source.get(item)
      if e is None: continue
      if st_parent is not None and is__sticky_kept(st_parent ,e.st ,owner_source):
        m.refuse("permission" ,item ,"the sticky bit of its directory keeps the source account from moving it")
      if stat.S_ISDIR(e.st.st_mode) and not is__permitted(e.st ,owner_source ,PERMISSION_WRITE):
        refuse(item ,PERMISSION_WRITE ,"source")
  # the destination: search down to the destination directory, write in it
  for path in (list__directory_above(path_destination) if path_destination else []):
    directory__check(m.destination.fd_root ,path ,owner_destination ,PERMISSION_SEARCH ,"destination")
  directory__check(m.destination.fd_root ,path_destination ,owner_destination ,PERMISSION_WRITE | PERMISSION_SEARCH ,"destination")
  # each directory an entry is placed in, or replaced in, and what is replaced
  for placement in m.plan.list_placement:
    parent = path__parent(placement.destination)
    if parent != path_destination:
      directory__check(m.destination.fd_root ,parent ,owner_destination ,PERMISSION_WRITE | PERMISSION_SEARCH ,"destination")
    if not placement.is__replace: continue
    replaced = m.dict_entry_destination.get(placement.destination)
    if replaced is None: continue
    try:
      st_parent = m.observe.stat_directory(m.destination.fd_root ,parent)
      if is__sticky_kept(st_parent ,replaced.st ,owner_destination):
        m.refuse("permission" ,placement.destination ,"the sticky bit of its directory keeps the destination account from replacing it")
    except OSError:
      pass
    for path ,e in m.dict_entry_destination.items():
      if path == placement.destination or path__is_below(path ,placement.destination):
        if stat.S_ISDIR(e.st.st_mode) and not is__permitted(e.st ,owner_destination ,PERMISSION_WRITE | PERMISSION_SEARCH | PERMISSION_READ):
          refuse(path ,PERMISSION_WRITE | PERMISSION_SEARCH | PERMISSION_READ ,"destination")
