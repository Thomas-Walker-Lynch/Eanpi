#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Protocol_0

Smoke tests, and the FUSE wire format: every Eanpi module imports from
consumer/Eanpi; each structure has the size the kernel's fuse.h gives for
protocol 7.39; and each request and reply packs and unpacks to the same fields.
"""

import sys ,os ,importlib

import Mosaic
import Fixture
import Protocol as P

LIST_MODULE = (
  "Version" ,"Kernel" ,"Protocol" ,"IdMap" ,"Node" ,"Handle" ,"Store" ,"Mount" ,"Operation" ,"Hold"
  ,"Server" ,"Transfer·Plan" ,"Transfer·Journal" ,"Transfer·Recovery" ,"Transfer" ,"Control"
)

# fuse.h, protocol 7.39
SIZE = {
  "in_header": 40 ,"out_header": 16 ,"attr": 88 ,"entry_out": 40 ,"attr_out": 16 ,"forget_in": 8
  ,"forget_one": 16 ,"batch_forget_in": 8 ,"getattr_in": 16 ,"setattr_in": 88 ,"mknod_in": 16
  ,"mkdir_in": 8 ,"rename_in": 8 ,"rename2_in": 16 ,"link_in": 8 ,"open_in": 8 ,"create_in": 16
  ,"open_out": 16 ,"release_in": 24 ,"flush_in": 24 ,"read_in": 40 ,"write_in": 40 ,"write_out": 8
  ,"statfs_out": 80 ,"fsync_in": 16 ,"setxattr_in": 8 ,"getxattr_in": 8 ,"getxattr_out": 8
  ,"access_in": 8 ,"init_in": 64 ,"init_out": 64 ,"interrupt_in": 8 ,"fallocate_in": 32
  ,"lseek_in": 24 ,"lseek_out": 8 ,"dirent": 24
}


def test_import_0(io):
  list_condition = []
  for name in LIST_MODULE:
    try:
      module = importlib.import_module(name)
      where = os.path.dirname(os.path.abspath(module.__file__))
      list_condition.append((f"{name} from consumer/Eanpi" ,where.endswith(os.path.join("consumer" ,"Eanpi"))))
    except Exception as e:
      list_condition.append((f"{name} imports: {e}" ,False))
  import Version
  list_condition.append(("VERSION" ,Version.VERSION == f"v{Version.STANDARD}.{Version.PASS}"))
  return Fixture.all__logged("test_import_0" ,list_condition)

def test_size_0(io):
  list_condition = [(f"{name} is {size}" ,P.size(name) == size) for name ,size in SIZE.items()]
  list_condition.append(("entry reply 128" ,len(P.entry__pack(2 ,{})) == 128))
  list_condition.append(("attr reply 104" ,len(P.attr_out__pack({})) == 104))
  return Fixture.all__logged("test_size_0" ,list_condition)

def field__sample(name ,seed):
  """A dictionary of distinct small values for each field of a structure."""
  format ,list_name = P.STRUCT[name]
  return {n: (seed + i) % 250 + 1 for i ,n in enumerate(list_name)}

def test_request_0(io):
  """Every request the module knows packs and unpacks to the same fields."""
  list_condition = []
  for opcode ,(name_struct ,count_name ,has_data) in P.BODY.items():
    field = field__sample(name_struct ,opcode) if name_struct else {}
    list_name = [f"name{i}-{opcode}".encode() for i in range(count_name)]
    data = b"data-" + str(opcode).encode() if has_data else b""
    list_forget = [{"nodeid": 7 ,"nlookup": 3} ,{"nodeid": 9 ,"nlookup": 1}] if opcode == P.BATCH_FORGET else ()
    if has_data: field["size"] = len(data)
    raw = P.request__pack(opcode ,unique=1000 + opcode ,nodeid=33 ,uid=1500 ,gid=1501 ,pid=99 ,field=field ,list_name=list_name ,data=data ,list_forget=list_forget)
    r = P.request__unpack(raw)
    label = P.NAME_OF_OPCODE[opcode]
    if opcode == P.BATCH_FORGET: field["count"] = 2
    list_condition += [
      (f"{label} header" ,(r.opcode ,r.unique ,r.nodeid ,r.uid ,r.gid ,r.pid ,r.length) == (opcode ,1000 + opcode ,33 ,1500 ,1501 ,99 ,len(raw)))
      ,(f"{label} field" ,r.field == field)
      ,(f"{label} names" ,r.list_name == list_name)
      ,(f"{label} data" ,r.data == data)
      ,(f"{label} forgets" ,r.list_forget == list(list_forget))
    ]
  return Fixture.all__logged("test_request_0" ,list_condition)

def test_reply_0(io):
  attr = field__sample("attr" ,3)
  header ,payload = P.reply__unpack(P.reply__pack(77 ,P.entry__pack(12 ,attr)))
  entry ,attr_back = P.entry__unpack(payload)
  header_error ,payload_error = P.reply__unpack(P.reply__pack(78 ,b"ignored" ,error=2))
  header_attr ,payload_attr = P.reply__unpack(P.reply__pack(79 ,P.attr_out__pack(attr)))
  list_dirent = [(5 ,1 ,P.DT_DIR ,b".") ,(6 ,2 ,P.DT_REG ,b"a-name") ,(7 ,3 ,P.DT_LNK ,b"exactly8")]
  raw_dirent = b"".join(P.dirent__pack(*e) for e in list_dirent)
  init = field__sample("init_out" ,5)
  return Fixture.all__logged("test_reply_0" ,[
    ("reply header" ,header == {"len": 16 + 128 ,"error": 0 ,"unique": 77})
    ,("entry nodeid and timeouts" ,(entry["nodeid"] ,entry["entry_valid"] ,entry["attr_valid"]) == (12 ,0 ,0))
    ,("entry attr" ,attr_back == attr)
    ,("error reply" ,header_error == {"len": 16 ,"error": -2 ,"unique": 78} and payload_error == b"")
    ,("attr reply" ,P.attr_out__unpack(payload_attr)[1] == attr and P.attr_out__unpack(payload_attr)[0]["attr_valid"] == 0)
    ,("dirent records padded to 8" ,len(raw_dirent) % 8 == 0)
    ,("dirent round trip" ,P.dirent__unpack(raw_dirent) == list_dirent)
    ,("init_out round trip" ,P.unpack("init_out" ,P.pack("init_out" ,**init)) == init)
  ])

def test_short_init_0(io):
  """An older kernel's INIT is 16 bytes; it unpacks with the rest 0."""
  raw = P.pack("in_header" ,len=56 ,opcode=P.INIT ,unique=1) + P.pack("init_in" ,major=7 ,minor=31 ,max_readahead=4096 ,flags=3)[:16]
  r = P.request__unpack(raw)
  return Fixture.all__logged("test_short_init_0" ,[
    ("fields" ,(r.field["major"] ,r.field["minor"] ,r.field["max_readahead"] ,r.field["flags"] ,r.field["flags2"]) == (7 ,31 ,4096 ,3 ,0))
  ])


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
