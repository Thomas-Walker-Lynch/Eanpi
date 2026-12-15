# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Handle

The handle table of one mount: the server's record of each open file and
open directory. OPEN, CREATE and OPENDIR make a handle; RELEASE and
RELEASEDIR end it. The kernel keeps a file open, and so its handle, for as
long as any process holds it, through dup, fork, a descriptor passed over a
socket, or a memory map, so the table is an exact record of which entries
are attached. A handle records the thread id and uid of the process that
opened the file, from the request's header; that process is not
necessarily the one holding the file now.
"""

import os


class Handle:

  def __init__(self ,fh ,node ,fd ,flags ,pid ,uid ,is__directory):
    self.fh = fh
    self.node = node
    self.fd = fd
    self.flags = flags
    self.pid = pid
    self.uid = uid
    self.is__directory = is__directory
    self.list_entry = None   # a directory's listing, made at the first READDIR from offset 0


class HandleTable:

  def __init__(self):
    self.dict_handle = {}
    self.fh_next = 1

  def make(self ,node ,fd ,flags ,pid ,uid ,is__directory=False):
    handle = Handle(self.fh_next ,node ,fd ,flags ,pid ,uid ,is__directory)
    self.fh_next += 1
    self.dict_handle[handle.fh] = handle
    return handle

  def get(self ,fh):
    return self.dict_handle.get(fh)

  def end(self ,fh):
    """Ends a handle and closes its descriptor. Returns the handle, or None."""
    handle = self.dict_handle.pop(fh ,None)
    if handle is None: return None
    try:
      os.close(handle.fd)
    except OSError:
      pass
    return handle

  def list__handle(self):
    return list(self.dict_handle.values())

  def close_all(self):
    for fh in list(self.dict_handle):
      self.end(fh)
