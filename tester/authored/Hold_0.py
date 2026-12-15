#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Hold_0

With a hold set, a request touching it is queued and one not touching it is
answered; release answers the queue in arrival order against the store as
it is then; an INTERRUPT for a held request answers it EINTR. A wide hold
holds every request but those never held.
"""

import sys ,os ,errno

import Mosaic
import Fixture
import Protocol as P
import Server


def setup():
  """A store holding a/f (the item), b/ (the destination) and c/ (elsewhere)."""
  place = Fixture.Place()
  server = Server.Server()
  mount ,channel ,store = Fixture.mount__record(place ,"store" ,server)
  for d in ("a" ,"b" ,"c"): os.mkdir(os.path.join(store ,d))
  with open(os.path.join(store ,"a" ,"f") ,"w") as f: f.write("item")
  client = Fixture.Client(server ,mount ,channel)
  client.init()
  node = {}
  node["a"] = client.lookup(1 ,b"a")[1]
  node["b"] = client.lookup(1 ,b"b")[1]
  node["c"] = client.lookup(1 ,b"c")[1]
  node["f"] = client.lookup(node["a"] ,b"f")[1]
  return place ,server ,mount ,client ,store ,node

def key(mount ,nodeid):
  return mount.node_table.get(nodeid).key

def list__unique(channel):
  return [P.reply__unpack(raw)[0]["unique"] for raw in channel.list_reply]

def test_narrow_0(io):
  place ,server ,mount ,client ,store ,node = setup()
  try:
    fh = client.open(node["f"])[1]
    server.hold__narrow({mount: {key(mount ,node["a"]) ,key(mount ,node["b"]) ,key(mount ,node["f"])}})
    u_getattr_a = client.send(P.GETATTR ,node["a"] ,field=dict(getattr_flags=0))
    u_lookup_b = client.send(P.LOOKUP ,node["b"] ,list_name=[b"new"])
    u_read_f = client.send(P.READ ,node["f"] ,field=dict(fh=fh ,offset=0 ,size=100))
    u_rename_into_b = client.send(P.RENAME ,node["c"] ,field=dict(newdir=node["b"]) ,list_name=[b"x" ,b"y"])
    u_getattr_c = client.send(P.GETATTR ,node["c"] ,field=dict(getattr_flags=0))
    u_lookup_c = client.send(P.LOOKUP ,node["c"] ,list_name=[b"none"])
    answered_during = list__unique(client.channel)
    held_count = server.hold.count__held()
    client.channel.take()
    # the transfer's work, done on the store directly
    with open(os.path.join(store ,"b" ,"new") ,"w") as f: f.write("placed")
    server.hold__end()
    order = list__unique(client.channel)
    error_lookup ,payload_lookup = client.reply(u_lookup_b)
    return Fixture.all__logged("test_narrow_0" ,[
      ("untouching answered at once" ,answered_during == [u_getattr_c ,u_lookup_c])
      ,("touching held" ,held_count == 4)
      ,("released in arrival order" ,order == [u_getattr_a ,u_lookup_b ,u_read_f ,u_rename_into_b])
      ,("answered against the new state" ,error_lookup == 0)
      ,("hold ended" ,not server.hold.is__active())
    ])
  finally:
    place.close()

def test_wide_0(io):
  place ,server ,mount ,client ,store ,node = setup()
  try:
    fh = client.open(node["f"])[1]
    server.hold__wide([mount])
    u_c = client.send(P.GETATTR ,node["c"] ,field=dict(getattr_flags=0))
    u_root = client.send(P.STATFS ,1)
    u_a = client.send(P.GETATTR ,node["a"] ,field=dict(getattr_flags=0))
    client.send(P.RELEASE ,node["f"] ,field=dict(fh=fh))
    client.send(P.FORGET ,node["c"] ,field=dict(nlookup=1))
    answered_wide = list__unique(client.channel)
    handle_gone = mount.handle_table.get(fh) is None
    node_gone = mount.node_table.get(node["c"]) is None
    client.channel.take()
    server.hold__narrow({mount: {key(mount ,node["a"])}})
    released = list__unique(client.channel)
    client.channel.take()
    server.hold__end()
    last = list__unique(client.channel)
    return Fixture.all__logged("test_wide_0" ,[
      ("only RELEASE answered under the wide hold" ,len(answered_wide) == 1 and answered_wide[0] not in (u_c ,u_root ,u_a))
      ,("RELEASE ended the handle" ,handle_gone)
      ,("FORGET dropped the node" ,node_gone)
      ,("narrowing released the untouching, in order" ,released == [u_c ,u_root])
      ,("the end released the rest" ,last == [u_a])
    ])
  finally:
    place.close()

def test_interrupt_0(io):
  place ,server ,mount ,client ,store ,node = setup()
  try:
    server.hold__narrow({mount: {key(mount ,node["a"])}})
    u_held = client.send(P.GETATTR ,node["a"] ,field=dict(getattr_flags=0))
    u_other = client.send(P.GETATTR ,node["a"] ,field=dict(getattr_flags=0))
    client.send(P.INTERRUPT ,0 ,field=dict(unique=u_held))
    client.send(P.INTERRUPT ,0 ,field=dict(unique=999999))
    error_interrupted ,_ = client.reply(u_held)
    count_after = server.hold.count__held()
    server.hold__end()
    error_other ,_ = client.reply(u_other)
    return Fixture.all__logged("test_interrupt_0" ,[
      ("interrupted answered EINTR at once" ,error_interrupted == errno.EINTR)
      ,("removed from the queue" ,count_after == 1)
      ,("an unknown INTERRUPT is passed over" ,client.channel.list_reply == [])
      ,("the other answered at the end" ,error_other == 0)
    ])
  finally:
    place.close()

def test_other_mount_0(io):
  place ,server ,mount ,client ,store ,node = setup()
  try:
    mount_2 ,channel_2 ,store_2 = Fixture.mount__record(place ,"store_2" ,server)
    client_2 = Fixture.Client(server ,mount_2 ,channel_2)
    client_2.init()
    server.hold__wide([mount])
    u_1 = client.send(P.GETATTR ,1 ,field=dict(getattr_flags=0))
    error_2 = client_2.getattr(1)[0]
    held = server.hold.count__held()
    server.hold__end()
    return Fixture.all__logged("test_other_mount_0" ,[
      ("another mount is served" ,error_2 == 0)
      ,("this mount held" ,held == 1)
      ,("released" ,client.reply(u_1)[0] == 0)
    ])
  finally:
    place.close()


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
