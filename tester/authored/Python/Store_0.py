#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Store_0

The resolution rules, on a temporary directory: a link is not followed, a
name holding '/' is refused, and a path given on the control socket cannot
leave the store, pass a link, or reach a file through '..'.
"""

import sys ,os ,stat ,errno

import Mosaic
import Fixture
import Store


def errno__of(function ,*argument):
  try:
    function(*argument)
  except OSError as e:
    return e.errno
  return 0

def place__make():
  place = Fixture.Place()
  store = place.store__make("store")
  outside = place.path("outside")
  os.mkdir(outside)
  with open(os.path.join(outside ,"secret") ,"w") as f: f.write("secret")
  os.mkdir(os.path.join(store ,"d"))
  with open(os.path.join(store ,"d" ,"f") ,"w") as f: f.write("in")
  os.symlink(outside ,os.path.join(store ,"out"))
  os.symlink("../outside/secret" ,os.path.join(store ,"d" ,"up"))
  fd_root = os.open(store ,os.O_PATH | os.O_DIRECTORY)
  return place ,store ,fd_root

def test_link_not_followed_0(io):
  place ,store ,fd_root = place__make()
  try:
    fd = Store.entry__open(fd_root ,b"out")
    kind = stat.S_IFMT(os.stat(fd).st_mode)
    os.close(fd)
    fd_d = Store.entry__open(fd_root ,b"d")
    return Fixture.all__logged("test_link_not_followed_0" ,[
      ("O_PATH on the link itself" ,kind == stat.S_IFLNK)
      ,("stat of the link" ,stat.S_ISLNK(Store.entry__stat(fd_root ,b"out").st_mode))
      ,("directory open refuses a link" ,errno__of(Store.directory__open_child ,fd_root ,b"out") in (errno.ELOOP ,errno.ENOTDIR))
      ,("listing" ,Store.list__name(fd_d) == [b"f" ,b"up"])
    ])
  finally:
    os.close(fd_root)
    place.close()

def test_name_refused_0(io):
  place ,store ,fd_root = place__make()
  try:
    return Fixture.all__logged("test_name_refused_0" ,[
      ("slash" ,errno__of(Store.entry__open ,fd_root ,b"d/f") == errno.EINVAL)
      ,("dot" ,errno__of(Store.entry__open ,fd_root ,b".") == errno.EINVAL)
      ,("dot dot" ,errno__of(Store.entry__open ,fd_root ,b"..") == errno.EINVAL)
      ,("empty" ,errno__of(Store.entry__open ,fd_root ,b"") == errno.EINVAL)
      ,("NUL" ,errno__of(Store.name__check ,b"a\0b") == errno.EINVAL)
      ,("plain name" ,Store.name__check(b"f") == b"f")
    ])
  finally:
    os.close(fd_root)
    place.close()

def test_control_path_0(io):
  place ,store ,fd_root = place__make()
  try:
    fd = Store.path__resolve(fd_root ,b"d/f")
    is__file = stat.S_ISREG(os.stat(fd).st_mode)
    os.close(fd)
    fd_parent ,name = Store.parent__resolve(fd_root ,b"d//f")
    is__parent = name == b"f" and os.stat(fd_parent).st_ino == os.stat(os.path.join(store ,"d")).st_ino
    os.close(fd_parent)
    fd_link = Store.path__resolve(fd_root ,b"out")
    is__link_itself = stat.S_ISLNK(os.stat(fd_link).st_mode)
    os.close(fd_link)
    return Fixture.all__logged("test_control_path_0" ,[
      ("resolves within" ,is__file)
      ,("parent and name" ,is__parent)
      ,("last link not followed" ,is__link_itself)
      ,("through a link refused" ,errno__of(Store.path__resolve ,fd_root ,b"out/secret") in (errno.ELOOP ,errno.EXDEV))
      ,("dot dot refused" ,errno__of(Store.path__resolve ,fd_root ,b"d/../d/f") == errno.EINVAL)
      ,("leaving refused" ,errno__of(Store.path__resolve ,fd_root ,b"../outside/secret") == errno.EINVAL)
      ,("absolute refused" ,errno__of(Store.path__resolve ,fd_root ,b"/etc/passwd") == errno.EINVAL)
      ,("relative link not followed" ,errno__of(Store.path__resolve ,fd_root ,b"d/up/x") in (errno.ELOOP ,errno.EXDEV ,errno.ENOTDIR))
      ,("root is no item" ,errno__of(Store.parent__resolve ,fd_root ,b"") == errno.EINVAL)
      ,("missing" ,errno__of(Store.path__resolve ,fd_root ,b"d/none") == errno.ENOENT)
    ])
  finally:
    os.close(fd_root)
    place.close()

def test_tree_delete_0(io):
  place ,store ,fd_root = place__make()
  try:
    Store.tree__delete(fd_root ,b"d")
    Store.tree__delete(fd_root ,b"out")
    Store.tree__delete(fd_root ,b"none")
    return Fixture.all__logged("test_tree_delete_0" ,[
      ("tree gone" ,not os.path.lexists(os.path.join(store ,"d")))
      ,("link gone" ,not os.path.lexists(os.path.join(store ,"out")))
      ,("what links led to kept" ,os.path.exists(place.path("outside" ,"secret")))
    ])
  finally:
    os.close(fd_root)
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
