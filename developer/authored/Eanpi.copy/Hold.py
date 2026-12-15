# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Hold

Which requests a transfer holds, the queue of held requests, and their
release.

While a transfer has a hold on a mount, a request on that mount is held
when it touches the hold. A wide hold touches every request but those never
held. A narrow hold is a set of keys, the device and inode numbers of
entries, and a request touches it when:

  1. its node is in the set;
  2. it names an entry in a directory whose node is in the set: the parent of
     LOOKUP, CREATE, MKNOD, MKDIR, SYMLINK, UNLINK and RMDIR, the new parent
     of LINK, and either parent of RENAME and RENAME2; or
  3. it is made on a handle whose node is in the set.

FORGET, BATCH_FORGET, RELEASE, RELEASEDIR and INTERRUPT are never held: the
first two have no reply, and the kernel does not wait on the next two. INIT
and DESTROY are not held either.

A held request is kept unanswered; the process that made it waits. Held
requests are released in the order they arrived. The server answers them.
"""

import Protocol as P

WIDE = "wide"

OPCODE_NEVER_HELD = frozenset((P.FORGET ,P.BATCH_FORGET ,P.RELEASE ,P.RELEASEDIR ,P.INTERRUPT ,P.INIT ,P.DESTROY))


class Held:
  def __init__(self ,mount ,request):
    self.mount = mount
    self.request = request


def set__key_touched(mount ,request):
  """The keys of the entries a request touches: its node, which for a request
  naming an entry is the parent; the new parent of RENAME; the old node of
  LINK; and the node of its handle."""
  list_id = [request.nodeid]
  f = request.field
  if request.opcode in (P.RENAME ,P.RENAME2): list_id.append(f.get("newdir" ,0))
  if request.opcode == P.LINK: list_id.append(f.get("oldnodeid" ,0))
  result = set()
  for id in list_id:
    node = mount.node_table.get(id)
    if node is not None: result.add(node.key)
  if "fh" in f:
    handle = mount.handle_table.get(f["fh"])
    if handle is not None: result.add(handle.node.key)
  return result


class Hold:

  def __init__(self):
    self.dict_state = {}   # mount -> WIDE or a set of keys
    self.list_held = []

  def is__active(self):
    return bool(self.dict_state)

  def count__held(self):
    return len(self.list_held)

  def is__touched(self ,mount ,request):
    """Whether the request touches a hold on its mount."""
    if request.opcode in OPCODE_NEVER_HELD: return False
    state = self.dict_state.get(mount)
    if state is None: return False
    if state is WIDE: return True
    return not state.isdisjoint(set__key_touched(mount ,request))

  def take(self ,mount ,request):
    """Holds the request when it touches a hold, returning True; otherwise
    returns False and the server answers it."""
    if not self.is__touched(mount ,request): return False
    self.list_held.append(Held(mount ,request))
    return True

  def wide(self ,list_mount):
    for mount in list_mount:
      self.dict_state[mount] = WIDE

  def narrow(self ,dict_key):
    """Replaces the hold on each mount given by its set of keys. Returns the
    held requests that no longer touch a hold, in the order they arrived."""
    for mount ,set_key in dict_key.items():
      self.dict_state[mount] = frozenset(set_key)
    return self.release__untouched()

  def release__untouched(self):
    released = []
    kept = []
    for held in self.list_held:
      if self.is__touched(held.mount ,held.request): kept.append(held)
      else: released.append(held)
    self.list_held = kept
    return released

  def end(self):
    """Ends every hold. Returns every held request, in the order they arrived."""
    self.dict_state = {}
    released = self.list_held
    self.list_held = []
    return released

  def interrupt(self ,mount ,unique):
    """Removes and returns the held request of mount with unique, or None."""
    for i ,held in enumerate(self.list_held):
      if held.mount is mount and held.request.unique == unique:
        del self.list_held[i]
        return held
    return None

  def drop__mount(self ,mount):
    """Forgets every hold and held request of a mount whose connection ended."""
    self.dict_state.pop(mount ,None)
    self.list_held = [h for h in self.list_held if h.mount is not mount]
