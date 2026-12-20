#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Recovery_0

A transfer stopped by a crash the test injects (Transfer·Recovery.Crash,
raised by the hook: no undo, as a power cut) is recovered when its mounts
are made again by a new server. The crash points are not listed by hand:
a transfer made without a crash records every point its hook is called at,
and the test crashes at each in turn. Before the point of no return,
committed, the transfer is undone; at or after it, finished. The stores end
as before the transfer or as after it, never between, and the storage ends
with an empty stage and no open transfer.

Then: a recovery itself crashed, and recovered again; the disk changed
while the transfer was stopped, so recovery waits for a person, whose
choices complete, rollback and keep are carried out, and a choice that
cannot be is refused; a storage that came back backwards; a transfer
between two storages crashed between the writes of its two records; and
the destination mounted before the source.
"""

import sys ,os ,errno

import Mosaic
import Fixture
import Server

Test = Fixture.module("Transfer_0")
Recovery = Fixture.module("Transfer·Recovery")
Record = Fixture.module("Transfer·Record")

SOURCE = {"a": None ,"a/f": b"free" ,"a/s": None ,"a/s/t": b"t" ,"b": None ,"b/d": None ,"b/d/n": b"new"}
DESTINATION = {"to/d": None ,"to/d/o": b"old"}
ITEM = [b"a/f" ,b"a/s" ,b"b/d"]


def state(place ,storage_destination="data"):
  return (
    Fixture.tree__read(place.store__path("source"))
    ,Fixture.tree__read(place.store__path("destination" ,storage_destination))
  )

def owner__of(name):
  return Test.OWNER_DESTINATION if name == "destination" and os.geteuid() == 0 else None

def outside__of(name):
  return (1501 ,1501) if name == "destination" else None

def setup(storage_destination="data"):
  place = Fixture.Place()
  if storage_destination != "data": place.storage__make(storage_destination)
  server = Server.Server()
  source ,_ ,ss = Fixture.mount__record(place ,"source" ,server)
  destination ,_ ,sd = Fixture.mount__record(place ,"destination" ,server ,owner_inside=owner__of("destination") ,outside=outside__of("destination") ,storage=storage_destination)
  Fixture.tree__write(ss ,SOURCE)
  Fixture.tree__write(sd ,dict(DESTINATION ,to=None) ,owner__of("destination"))
  return place ,server ,source ,destination

def mount__again(place ,server ,name ,storage="data" ,continuity="new"):
  return Fixture.mount__record(place ,name ,server ,owner_inside=owner__of(name) ,outside=outside__of(name) ,is__existing=True ,storage=storage ,continuity=continuity)[0]

def transfer__crash(server ,source ,destination ,operation ,point ,observe=None):
  """Makes the transfer, crashing at point. True when it crashed."""
  def hook(at):
    if at == point: raise Recovery.Crash(at)
  try:
    Test.transfer(server ,source ,destination ,ITEM ,operation=operation ,collision="replace" ,hook=hook ,observe=observe)
    return False
  except Recovery.Crash:
    return True

def server__drop(server):
  for mount in list(server.list_mount): mount.close()

def expected(operation ,observe=None):
  """(before ,after ,list of hook points) of a transfer made without a crash."""
  place ,server ,source ,destination = setup()
  try:
    before = state(place)
    list_point = []
    result = Test.transfer(server ,source ,destination ,ITEM ,operation=operation ,collision="replace" ,hook=list_point.append ,observe=observe)
    if result.outcome != "done": raise RuntimeError(f"the transfer without a crash: {result.outcome}")
    return before ,state(place) ,list_point
  finally:
    place.close()

def crash__recover(operation ,point ,observe=None ,order=("source" ,"destination") ,damage=None ,hook_recovery=None):
  """Crashes a transfer at point, then recovers it with a new server mounting
  the stores in order. Returns (state ,is__clean ,waiting for a store ,error
  of a mount refused ,place left open)."""
  place ,server ,source ,destination = setup()
  if not transfer__crash(server ,source ,destination ,operation ,point ,observe):
    place.close()
    raise RuntimeError(f"no crash at {point}")
  server__drop(server)
  if damage is not None: damage(place)
  server_again = Server.Server()
  server_again.hook_recovery = hook_recovery
  error = None
  try:
    for name in order: mount__again(place ,server_again ,name)
  except OSError as e:
    error = e
  except Recovery.Crash:
    error = "crash"
  destination_again = server_again.mount__find_store(place.store__path("destination"))
  is__clean = destination_again is not None and Fixture.is__clean(destination_again)
  return state(place) ,is__clean ,list(server_again.list_recovery_pending) ,error ,place

def points__check(operation ,name ,observe=None):
  before ,after ,list_point = expected(operation ,observe)
  index_commit = list_point.index("committed")
  list_condition = [(f"{name}: the points include committed and finished" ,"committed" in list_point and "finished" in list_point)]
  for i ,point in enumerate(list_point):
    got ,is__clean ,pending ,error ,place = crash__recover(operation ,point ,observe)
    place.close()
    want = before if i < index_commit else after
    list_condition += [
      (f"{name}, crash at {point}: {'undone' if want is before else 'finished'}" ,got == want and error is None)
      ,(f"{name}, crash at {point}: clean" ,is__clean)
      ,(f"{name}, crash at {point}: nothing waiting" ,pending == [])
    ]
  return list_condition


def test_move_0(io):
  return Fixture.all__logged("test_move_0" ,points__check("move" ,"move"))

def test_copy_0(io):
  return Fixture.all__logged("test_copy_0" ,points__check("copy" ,"copy"))

def test_move_between_filesystems_0(io):
  observe = Fixture.observe__make(is__same_filesystem=False)
  return Fixture.all__logged("test_move_between_filesystems_0" ,points__check("move" ,"move between file systems" ,observe))

def test_recovery_crashed_0(io):
  """A recovery stopped by a crash partway, then recovered by another server."""
  list_condition = []
  for operation ,point ,point_recovery ,observe ,is__after in (
    ("move" ,"place 1" ,"unplace 1" ,None ,False)
    ,("move" ,"place 2" ,"unstage 0" ,None ,False)
    ,("move" ,"committed" ,"finished" ,Fixture.observe__make(is__same_filesystem=False) ,True)
    ,("move" ,"delete 0" ,"delete 1" ,Fixture.observe__make(is__same_filesystem=False) ,True)
  ):
    before ,after ,_ = expected(operation ,observe)
    def hook(at ,point_recovery=point_recovery):
      if at == point_recovery: raise Recovery.Crash(at)
    got ,is__clean ,pending ,error ,place = crash__recover(operation ,point ,observe ,hook_recovery=hook)
    try:
      server_third = Server.Server()
      for name in ("source" ,"destination"): mount__again(place ,server_third ,name)
      third = state(place)
      is__clean_third = Fixture.is__clean(server_third.mount__find_store(place.store__path("destination")))
    finally:
      place.close()
    label = f"{operation} crashed at {point}, recovery crashed at {point_recovery}"
    list_condition += [
      (f"{label}: the recovery was stopped" ,error == "crash")
      ,(f"{label}: recovered by a third server, {'finished' if is__after else 'undone'}" ,third == (after if is__after else before))
      ,(f"{label}: clean" ,is__clean_third)
    ]
  return Fixture.all__logged("test_recovery_crashed_0" ,list_condition)

def damage__stage(place):
  """Appends to the file n of item 2, b/d, which waits in the stage."""
  path = os.path.join(place.storage() ,"home" ,"Account-Tree" ,"transfer" ,"stage" ,"T1" ,"2" ,"n")
  with open(path ,"ab") as f: f.write(b" changed")

def choose(choice ,point="place 1" ,damage=damage__stage):
  """Crashes at point, damages the disk, and makes the person's choice.
  Returns (the refused mount's error ,outcome ,state after ,is__clean ,the
  record's state ,the refusal of the choice)."""
  got ,is__clean ,pending ,error ,place = crash__recover("move" ,point ,damage=damage)
  try:
    server = Server.Server()
    refused = None
    outcome = None
    try:
      outcome = server.recover(place.storage() ,"T1" ,choice)
    except OSError as e:
      refused = e
    with Record.open(os.path.join(place.storage() ,"home" ,"Account-Tree" ,"transfer" ,"record.sqlite3")) as record:
      record_state = record.state("T1")
      waiting = record.list__waiting()
    clean = None
    if refused is None:
      for name in ("source" ,"destination"): mount__again(place ,server ,name)
      clean = Fixture.is__clean(server.mount__find_store(place.store__path("destination")))
    return error ,outcome ,state(place) ,clean ,record_state ,refused ,waiting
  finally:
    place.close()

def test_time_far_0(io):
  """A transfer of a file whose time is past the year 2262, crashed before
  and after the point of no return, is recovered: undone, or finished, with
  the time checked against the record and kept."""
  far = 12_000_000_000_000_000_000
  list_condition = []
  for point ,want in (("staged" ,"before") ,("committed" ,"after")):
    place ,server ,source ,destination = setup()
    try:
      os.utime(os.path.join(place.store__path("source") ,"a/f") ,ns=(far ,far))
      before = state(place)
      is__crashed = transfer__crash(server ,source ,destination ,"move" ,point)
      server__drop(server)
      server_again = Server.Server()
      error = None
      try:
        for name in ("source" ,"destination"): mount__again(place ,server_again ,name)
      except OSError as e:
        error = e
      destination_again = server_again.mount__find_store(place.store__path("destination"))
      at = os.path.join(place.store__path("source") ,"a/f") if want == "before" else os.path.join(place.store__path("destination") ,"to/f")
      list_condition += [
        (f"crash at {point}: crashed" ,is__crashed)
        ,(f"crash at {point}: recovered, no error" ,error is None and server_again.list_recovery_pending == [])
        ,(f"crash at {point}: {'undone' if want == 'before' else 'finished'}" ,(state(place) == before) == (want == "before"))
        ,(f"crash at {point}: the time kept" ,os.lstat(at).st_mtime_ns == far)
        ,(f"crash at {point}: clean" ,destination_again is not None and Fixture.is__clean(destination_again))
      ]
    finally:
      place.close()
  return Fixture.all__logged("test_time_far_0" ,list_condition)

def test_verify_0(io):
  before ,after ,_ = expected("move")
  e_rollback ,o_rollback ,s_rollback ,c_rollback ,r_rollback ,x_rollback ,w_rollback = choose("rollback")
  e_keep ,o_keep ,s_keep ,c_keep ,r_keep ,x_keep ,w_keep = choose("keep")
  e_complete ,o_complete ,s_complete ,c_complete ,r_complete ,x_complete ,w_complete = choose("complete")
  e_late ,o_late ,s_late ,c_late ,r_late ,x_late ,w_late = choose("rollback" ,point="committed" ,damage=damage__destination)
  def content__changed(entry):
    kind ,content ,mode = entry
    return (kind ,content + b" changed" ,mode)
  changed = dict(before[0])
  changed["b/d/n"] = content__changed(before[0]["b/d/n"])
  source_keep = {k: v for k ,v in changed.items() if not k.startswith("a/")}
  after_complete = (after[0] ,dict(after[1]))
  after_complete[1]["to/d/n"] = content__changed(after[1]["to/d/n"])
  destination_keep = {k: v for k ,v in after[1].items() if k != "to/d/n"}
  destination_keep["to/d/o"] = before[1]["to/d/o"]
  return Fixture.all__logged("test_verify_0" ,[
    ("the mount refused, waiting for a person" ,isinstance(e_rollback ,OSError) and e_rollback.errno == errno.EBUSY and "waits for a person" in str(e_rollback))
    ,("rollback: undone" ,o_rollback == "undone" and r_rollback == "undone" and w_rollback == [])
    ,("rollback: as before, the changed file at its source" ,s_rollback == (changed ,before[1]) and c_rollback)
    ,("keep: kept" ,o_keep == "kept" and r_keep == "kept")
    ,("keep: placed items stay, the staged one goes back to its source" ,s_keep == (source_keep ,destination_keep) and c_keep)
    ,("complete: finished" ,o_complete == "finished" and r_complete == "finished")
    ,("complete: as after, with the changed file" ,s_complete == after_complete and c_complete)
    ,("rollback refused after the point of no return" ,isinstance(x_late ,OSError) and x_late.errno == errno.EINVAL and r_late == "committed" and len(w_late) == 1)
  ])

def damage__destination(place):
  """Appends to the placed file f, at the destination."""
  with open(os.path.join(place.store__path("destination") ,"to" ,"f") ,"ab") as f: f.write(b" changed")

def test_continuity_0(io):
  """A storage found backwards: its record describes a past state, so the
  transfer waits for a person, though the disk agrees with the record."""
  before ,after ,_ = expected("move")
  place ,server ,source ,destination = setup()
  try:
    transfer__crash(server ,source ,destination ,"move" ,"staged")
    server__drop(server)
    server_again = Server.Server()
    mount__again(place ,server_again ,"source")
    error = None
    try:
      mount__again(place ,server_again ,"destination" ,continuity="backwards")
    except OSError as e:
      error = e
    outcome = server_again.recover(place.storage() ,"T1" ,"rollback")
    mount__again(place ,server_again ,"destination")
    return Fixture.all__logged("test_continuity_0" ,[
      ("waits for a person" ,isinstance(error ,OSError) and error.errno == errno.EBUSY)
      ,("rolled back" ,outcome == "undone" and state(place) == before)
      ,("clean" ,Fixture.is__clean(server_again.mount__find_store(place.store__path("destination"))))
    ])
  finally:
    place.close()

def test_two_storage_0(io):
  """A transfer between two storages, crashed between the writes of its
  records: the destination's record is written first, so recovery goes by
  the further of the two, and both records end alike."""
  list_condition = []
  for point ,is__after in (("placed destination" ,False) ,("committed destination" ,True) ,("finished destination" ,True)):
    place ,server ,source ,destination = setup("other")
    try:
      before = state(place ,"other")
      crashed = transfer__crash(server ,source ,destination ,"move" ,point)
      server__drop(server)
      server_again = Server.Server()
      mount__again(place ,server_again ,"source")
      mount__again(place ,server_again ,"destination" ,storage="other")
      got = state(place ,"other")
      list_state = []
      for storage in ("data" ,"other"):
        with Record.open(os.path.join(place.storage(storage) ,"home" ,"Account-Tree" ,"transfer" ,"record.sqlite3")) as record:
          list_state.append(record.state("T1"))
      want = "finished" if is__after else "undone"
      list_condition += [
        (f"crash at {point}: crashed" ,crashed)
        ,(f"crash at {point}: {want}" ,(got != before) == is__after and list_state == [want ,want])
        ,(f"crash at {point}: the item moved or back" ,("a/f" in got[0]) != is__after and ("to/f" in got[1]) == is__after)
      ]
    finally:
      place.close()
  return Fixture.all__logged("test_two_storage_0" ,list_condition)

def test_order_0(io):
  """The destination mounted first: its recovery waits for the source's store."""
  before ,after ,_ = expected("move")
  got_before ,clean_before ,_ ,error_before ,place = crash__recover("move" ,"staged" ,order=("destination" ,"source"))
  place.close()
  got_after ,clean_after ,_ ,error_after ,place = crash__recover("move" ,"committed" ,order=("destination" ,"source"))
  place.close()
  return Fixture.all__logged("test_order_0" ,[
    ("undone once the source is mounted" ,got_before == before and clean_before and error_before is None)
    ,("finished once the source is mounted" ,got_after == after and clean_after and error_after is None)
  ])


if __name__ == "__main__":
  sys.exit(Mosaic.Testbench.CLI(sys.modules[__name__]))
