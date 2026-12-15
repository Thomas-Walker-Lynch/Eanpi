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
"""

import os ,stat ,errno ,re

import Kernel
import Store

OPERATION = ("copy" ,"move")
COLLISION = ("refuse" ,"replace" ,"rename" ,"merge")
MERGE = ("update" ,"clobber" ,"skip" ,"rename")
PATTERN_ID = re.compile(r"\A[A-Za-z0-9._-]+\Z")

REASON = (
  "attached" ,"not_found" ,"ownership" ,"link_outside" ,"special_file"
  ,"mount_point" ,"immutable" ,"collision" ,"space" ,"into_itself"
)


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
    self.list_entry_source = []         # (path ,key) of the closure in the source store
    self.list_entry_destination = []    # (path ,key) of the closure in the destination store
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

def tree__walk(fd_parent ,name ,path ,mnt_id ,dev ,list_entry):
  """Appends each entry from name down, in sorted order, not following any
  link and not descending into a mount point."""
  st = os.stat(name ,dir_fd=fd_parent ,follow_symlinks=False)
  sx = Kernel.statx(fd_parent ,name)
  entry = Entry(path ,st ,sx)
  list_entry.append(entry)
  if not stat.S_ISDIR(st.st_mode) or sx.mnt_id != mnt_id or st.st_dev != dev: return
  fd = Store.directory__open_child(fd_parent ,name)
  try:
    for child in sorted(os.fsencode(n) for n in os.listdir(fd)):
      tree__walk(fd ,child ,path + b"/" + child ,mnt_id ,dev ,list_entry)
  finally:
    os.close(fd)

def is__mount_point(entry ,mount):
  return entry.sx.mnt_id != mount.mnt_id_store or entry.st.st_dev != mount.dev_store


# ----------------------------------------
# making the plan

class Maker:
  """The state of one plan's making."""

  def __init__(self ,mount_source ,mount_destination ,request ,dict_attached):
    self.source = mount_source
    self.destination = mount_destination
    self.request = request
    self.dict_attached = dict_attached
    self.plan = Plan(request)
    self.plan.store_source = mount_source.store
    self.plan.store_destination = mount_destination.store
    self.plan.owner = mount_destination.owner
    self.plan.is__same_filesystem = mount_source.mnt_id_store == mount_destination.mnt_id_store
    self.dict_taken = {}       # destination directory path -> names given in this plan
    self.dict_entry_source = {}       # path -> Entry, in walk order
    self.list_path_source = []        # the source paths in walk order: a subtree follows its root
    self.dict_index_source = {}
    self.dict_entry_destination = {}  # path -> Entry, in walk order

  def refuse(self ,reason ,entry ,detail=""):
    self.plan.list_refusal.append(Refusal(reason ,entry ,detail))

  # the source side

  def source__walk(self ,fd_parent ,name ,path):
    list_entry = []
    tree__walk(fd_parent ,name ,path ,self.source.mnt_id_store ,self.source.dev_store ,list_entry)
    for e in list_entry:
      self.dict_entry_source[e.path] = e
      self.dict_index_source[e.path] = len(self.list_path_source)
      self.list_path_source.append(e.path)
      self.plan.list_entry_source.append((e.path ,e.key))
      mode = e.st.st_mode
      if e.st.st_uid != self.source.owner[0]:
        self.refuse("ownership" ,e.path ,f"owned by inside uid {e.st.st_uid}, not {self.source.owner[0]}")
      if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        self.refuse("special_file" ,e.path ,kind__special(mode))
      if is__mount_point(e ,self.source):
        self.refuse("mount_point" ,e.path)
      if e.sx.is__immutable() or e.sx.is__append_only():
        self.refuse("immutable" ,e.path ,"immutable" if e.sx.is__immutable() else "append-only")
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
    tree__walk(fd_parent ,name ,path ,self.destination.mnt_id_store ,self.destination.dev_store ,list_entry)
    for e in list_entry:
      self.dict_entry_destination[e.path] = e
      self.plan.list_entry_destination.append((e.path ,e.key))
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


def make(mount_source ,mount_destination ,request ,dict_attached=None):
  """The Plan of request, from the source and destination mounts' stores.
  dict_attached maps the key of each entry with a handle open on it to a
  list of (mount point ,thread id ,uid) that opened it."""
  m = Maker(mount_source ,mount_destination ,request ,dict_attached or {})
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
        m.refuse("attached" ,path ,f"open through {os.fsdecode(target)} by thread {pid}, uid {uid}")
    for path ,key in plan.list_entry_source:
      plan.set_key_hold.add(key)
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
  s = os.statvfs(fd_destination)
  free = s.f_bavail * s.f_frsize
  if space > free or (s.f_files and inode > s.f_favail):
    m.refuse("space" ,m.request.path_destination ,f"needs {space} bytes and {inode} inodes; {free} bytes and {s.f_favail} inodes are free")
