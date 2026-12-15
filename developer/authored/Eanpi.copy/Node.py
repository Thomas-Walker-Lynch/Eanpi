# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Node

The node table of one mount: the server's record of each file the kernel
has been told about. A node holds an O_PATH descriptor on its entry in the
store, which follows the entry when it is renamed, its key, the device and
inode numbers of the entry, its kind, and the kernel's lookup count.

Node ids count up from 2; 1 is the store's root. There is one node for each
inode the kernel holds, so a file with two names seen through one mount has
one node. A node at lookup count zero is dropped and its descriptor closed.
A node whose entry a transfer removed from the mount stays until it is
forgotten, marked removed, and is then no longer found by its key, so the
inode coming back later is given a new node.
"""

import os ,stat


class Node:

  def __init__(self ,id ,fd ,st ,count_lookup):
    self.id = id
    self.fd = fd
    self.key = (st.st_dev ,st.st_ino)
    self.kind = stat.S_IFMT(st.st_mode)
    self.count_lookup = count_lookup
    self.is__removed = False

  def is__directory(self):
    return self.kind == stat.S_IFDIR

  def is__link(self):
    return self.kind == stat.S_IFLNK


class NodeTable:

  def __init__(self ,fd_root):
    """fd_root: an O_PATH descriptor on the store's root, which the table
    holds as node 1 and does not close."""
    st = os.stat(fd_root)
    self.dict_node = {}
    self.dict_key = {}
    self.id_next = 2
    root = Node(1 ,fd_root ,st ,1)
    self.dict_node[1] = root
    self.dict_key[root.key] = root

  def get(self ,id):
    """The node with id, or None."""
    return self.dict_node.get(id)

  def find__key(self ,key):
    return self.dict_key.get(key)

  def node__found(self ,fd ,st):
    """The node for the entry fd names, its lookup count raised by one, for
    a reply that gives it to the kernel. When the inode already has a node,
    fd is closed and that node is given."""
    key = (st.st_dev ,st.st_ino)
    node = self.dict_key.get(key)
    if node is not None:
      os.close(fd)
      node.count_lookup += 1
      return node
    node = Node(self.id_next ,fd ,st ,1)
    self.id_next += 1
    self.dict_node[node.id] = node
    self.dict_key[key] = node
    return node

  def forget(self ,id ,count):
    """Lowers a node's lookup count by count; at zero the node is dropped.
    The root is never dropped."""
    node = self.dict_node.get(id)
    if node is None or id == 1: return
    node.count_lookup -= count
    if node.count_lookup > 0: return
    del self.dict_node[id]
    if self.dict_key.get(node.key) is node: del self.dict_key[node.key]
    try:
      os.close(node.fd)
    except OSError:
      pass

  def remove__key(self ,set_key):
    """Marks removed the nodes whose keys are in set_key. Returns their ids."""
    list_id = []
    for key in set_key:
      node = self.dict_key.pop(key ,None)
      if node is not None and node.id != 1:
        node.is__removed = True
        list_id.append(node.id)
    return list_id

  def list__node(self):
    return list(self.dict_node.values())

  def close_all(self):
    for node in self.dict_node.values():
      if node.id == 1: continue
      try:
        os.close(node.fd)
      except OSError:
        pass
    self.dict_node = {1: self.dict_node[1]}
    self.dict_key = {self.dict_node[1].key: self.dict_node[1]}
