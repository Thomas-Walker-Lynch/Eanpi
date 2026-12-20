# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Record

A storage's record of the transfers that involve it: record.sqlite3 in the
storage's transfer directory, home/Account-Tree/transfer/, beside stage/.
It replaces the journal file of passes 1 to 3. A storage carries its record
with it, so a storage pulled out and plugged in elsewhere carries what is
needed to finish or undo its side.

Each table's columns are its fields. The record is written with
synchronous=FULL, in transactions, each made durable before it returns; a
state is written only after the work it records is durable, so the record
never says more was done than was.

A transfer's state, in order:

  planned     the plan is recorded; nothing has moved
  staged      every item is in the stage, durably
  placed      every item is at the destination; replaced entries wait in
              the stage; nothing is deleted
  committed   the point of no return: the transfer is finished, not undone
  finished    sources of a move between file systems, replaced entries and
              the stage are deleted
  undone      the transfer was undone; the stores are as before it
  kept        a person chose keep in the recover panel

wait_reason, when not empty, says why the transfer waits for a person.
"""

import os ,sqlite3 ,time ,importlib

Plan = importlib.import_module("Transfer·Plan")

STATE = ("planned" ,"staged" ,"placed" ,"committed" ,"finished" ,"undone" ,"kept")
STATE_OPEN = ("planned" ,"staged" ,"placed" ,"committed")
PART = ("source" ,"destination" ,"both")

SCHEMA = """
CREATE TABLE IF NOT EXISTS transfer (
  id                 TEXT PRIMARY KEY
  ,part              TEXT NOT NULL
  ,operation         TEXT NOT NULL
  ,source            BLOB NOT NULL
  ,destination       BLOB NOT NULL
  ,path_destination  BLOB NOT NULL
  ,collision         TEXT NOT NULL
  ,merge             TEXT NOT NULL
  ,store_source      BLOB NOT NULL
  ,store_destination BLOB NOT NULL
  ,storage_source    BLOB NOT NULL
  ,storage_destination BLOB NOT NULL
  ,owner_uid         INTEGER NOT NULL
  ,owner_gid         INTEGER NOT NULL
  ,is_same_filesystem INTEGER NOT NULL
  ,state             TEXT NOT NULL
  ,wait_reason       TEXT NOT NULL DEFAULT ''
  ,time_start        TEXT NOT NULL
  ,time_end          TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS transfer_item (
  transfer_id TEXT NOT NULL ,seq INTEGER NOT NULL ,path BLOB NOT NULL
  ,PRIMARY KEY (transfer_id ,seq)
);
CREATE TABLE IF NOT EXISTS placement (
  transfer_id   TEXT NOT NULL
  ,k            INTEGER NOT NULL
  ,source       BLOB NOT NULL
  ,destination  BLOB NOT NULL
  ,kind         INTEGER NOT NULL
  ,dev_source   INTEGER NOT NULL
  ,ino_source   INTEGER NOT NULL
  ,is_replace   INTEGER NOT NULL
  ,dev_replaced INTEGER
  ,ino_replaced INTEGER
  ,PRIMARY KEY (transfer_id ,k)
);
CREATE TABLE IF NOT EXISTS placement_mode (
  transfer_id TEXT NOT NULL ,k INTEGER NOT NULL ,relative BLOB NOT NULL ,mode INTEGER NOT NULL
  ,PRIMARY KEY (transfer_id ,k ,relative)
);
CREATE TABLE IF NOT EXISTS entry (
  transfer_id TEXT NOT NULL
  ,side       TEXT NOT NULL
  ,path       BLOB NOT NULL
  ,dev        INTEGER NOT NULL
  ,ino        INTEGER NOT NULL
  ,kind       INTEGER NOT NULL
  ,size       INTEGER NOT NULL
  ,mtime_ns   INTEGER NOT NULL
  ,uid        INTEGER NOT NULL
  ,gid        INTEGER NOT NULL
  ,mode       INTEGER NOT NULL
  ,PRIMARY KEY (transfer_id ,side ,path)
);
CREATE TABLE IF NOT EXISTS plan_path (
  transfer_id TEXT NOT NULL ,list TEXT NOT NULL ,seq INTEGER NOT NULL ,path BLOB NOT NULL
  ,PRIMARY KEY (transfer_id ,list ,seq)
);
CREATE TABLE IF NOT EXISTS transfer_log (
  transfer_id TEXT NOT NULL ,seq INTEGER NOT NULL ,time TEXT NOT NULL ,event TEXT NOT NULL ,detail TEXT NOT NULL
  ,PRIMARY KEY (transfer_id ,seq)
);
"""

LIST_PATH = ("same" ,"directory_merged" ,"dropped" ,"skipped")


def time__now():
  return time.strftime("UTC %Y-%m-%d %H:%M:%S" ,time.gmtime())


Fact = Plan.Fact


def time__record(ns):
  """A file's time in nanoseconds as the record keeps it: a signed 64-bit
  integer, the time taken modulo 2**64. A file system can hold a time past
  the year 2262, which SQLite's integer cannot, and the record compares a
  time, never reads one back as a time, so two times agree in the record
  when they agree on the disk. A time within the range is kept as it is."""
  return ((ns + (1 << 63)) % (1 << 64)) - (1 << 63)


class Record:
  """One storage's record, open."""

  def __init__(self ,filep):
    self.filep = filep
    self.connection = sqlite3.connect(filep ,isolation_level=None ,check_same_thread=False ,timeout=30)
    self.connection.execute("PRAGMA synchronous=FULL")
    self.connection.execute("PRAGMA foreign_keys=ON")
    self.connection.executescript(SCHEMA)
    try:
      os.chmod(filep ,0o600)
    except OSError:
      pass

  def close(self):
    if self.connection is not None:
      self.connection.close()
      self.connection = None

  def __enter__(self):
    return self

  def __exit__(self ,*exc):
    self.close()

  def transaction(self ,function):
    """Runs function(cursor) in one transaction, made durable before returning."""
    c = self.connection.cursor()
    c.execute("BEGIN IMMEDIATE")
    try:
      result = function(c)
      c.execute("COMMIT")
      return result
    except BaseException:
      c.execute("ROLLBACK")
      raise

  # ----------------------------------------
  # writing

  def plan__write(self ,plan ,part ,storage_source ,storage_destination):
    """Records a plan, in state planned. Refused when the id is recorded already."""
    request = plan.request
    def write(c):
      c.execute(
        "INSERT INTO transfer (id ,part ,operation ,source ,destination ,path_destination ,collision ,merge"
        " ,store_source ,store_destination ,storage_source ,storage_destination ,owner_uid ,owner_gid"
        " ,is_same_filesystem ,state ,time_start) VALUES (? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,'planned' ,?)"
        ,(request.id ,part ,request.operation ,request.source ,request.destination ,request.path_destination
          ,request.collision ,request.merge ,plan.store_source ,plan.store_destination
          ,storage_source ,storage_destination ,plan.owner[0] ,plan.owner[1] ,int(plan.is__same_filesystem) ,time__now())
      )
      for seq ,path in enumerate(request.list_item):
        c.execute("INSERT INTO transfer_item VALUES (? ,? ,?)" ,(request.id ,seq ,path))
      for p in plan.list_placement:
        c.execute(
          "INSERT INTO placement VALUES (? ,? ,? ,? ,? ,? ,? ,? ,? ,?)"
          ,(request.id ,p.index ,p.source ,p.destination ,p.kind ,p.key_source[0] ,p.key_source[1] ,int(p.is__replace)
            ,p.key_replaced[0] if p.key_replaced else None ,p.key_replaced[1] if p.key_replaced else None)
        )
        for relative ,mode in p.dict_mode.items():
          c.execute("INSERT INTO placement_mode VALUES (? ,? ,? ,?)" ,(request.id ,p.index ,relative ,mode))
      for f in plan.list_fact:
        c.execute(
          "INSERT INTO entry VALUES (? ,? ,? ,? ,? ,? ,? ,? ,? ,? ,?)"
          ,(request.id ,f.side ,f.path ,f.key[0] ,f.key[1] ,f.kind ,f.size ,time__record(f.mtime_ns) ,f.uid ,f.gid ,f.mode)
        )
      for name in LIST_PATH:
        for seq ,path in enumerate(getattr(plan ,"list_" + name)):
          c.execute("INSERT INTO plan_path VALUES (? ,? ,? ,?)" ,(request.id ,name ,seq ,path))
      log__write(c ,request.id ,"planned" ,f"{len(plan.list_placement)} placements")
    self.transaction(write)

  def state__set(self ,id ,state ,detail=""):
    """Records a transfer's new state, clearing any wait."""
    if state not in STATE: raise ValueError(f"no such state: {state}")
    def write(c):
      time_end = time__now() if state in ("finished" ,"undone" ,"kept") else ""
      c.execute("UPDATE transfer SET state = ? ,wait_reason = '' ,time_end = ? WHERE id = ?" ,(state ,time_end ,id))
      if c.rowcount != 1: raise KeyError(id)
      log__write(c ,id ,state ,detail)
    self.transaction(write)

  def wait__set(self ,id ,reason):
    """Records that a transfer waits for a person, and why."""
    def write(c):
      c.execute("UPDATE transfer SET wait_reason = ? WHERE id = ?" ,(reason ,id))
      log__write(c ,id ,"waiting_person" ,reason)
    self.transaction(write)

  def log__add(self ,id ,event ,detail=""):
    self.transaction(lambda c: log__write(c ,id ,event ,detail))

  # ----------------------------------------
  # reading

  def is__recorded(self ,id):
    return self.connection.execute("SELECT 1 FROM transfer WHERE id = ?" ,(id ,)).fetchone() is not None

  def state(self ,id):
    row = self.connection.execute("SELECT state FROM transfer WHERE id = ?" ,(id ,)).fetchone()
    return row[0] if row else None

  def wait_reason(self ,id):
    row = self.connection.execute("SELECT wait_reason FROM transfer WHERE id = ?" ,(id ,)).fetchone()
    return row[0] if row else None

  def list__open(self):
    """The ids of transfers neither finished, undone nor kept, in order."""
    return [r[0] for r in self.connection.execute(
      "SELECT id FROM transfer WHERE state IN ('planned' ,'staged' ,'placed' ,'committed') ORDER BY time_start ,id"
    )]

  def list__waiting(self):
    """(id ,state ,reason) of each open transfer waiting for a person."""
    return list(self.connection.execute(
      "SELECT id ,state ,wait_reason FROM transfer WHERE wait_reason != '' AND state IN ('planned' ,'staged' ,'placed' ,'committed') ORDER BY id"
    ))

  def list__log(self ,id):
    return [(r[0] ,r[1] ,r[2]) for r in self.connection.execute(
      "SELECT time ,event ,detail FROM transfer_log WHERE transfer_id = ? ORDER BY seq" ,(id ,)
    )]

  def row(self ,id):
    c = self.connection.execute("SELECT * FROM transfer WHERE id = ?" ,(id ,))
    r = c.fetchone()
    if r is None: return None
    return dict(zip([d[0] for d in c.description] ,r))

  def plan__read(self ,id):
    """The Plan recorded under id, with its facts."""
    t = self.row(id)
    if t is None: raise KeyError(id)
    list_item = [r[0] for r in self.connection.execute("SELECT path FROM transfer_item WHERE transfer_id = ? ORDER BY seq" ,(id ,))]
    request = Plan.Request(id ,t["operation"] ,t["source"] ,list_item ,t["destination"] ,t["path_destination"] ,t["collision"] ,t["merge"])
    plan = Plan.Plan(request)
    plan.store_source = bytes(t["store_source"])
    plan.store_destination = bytes(t["store_destination"])
    plan.owner = (t["owner_uid"] ,t["owner_gid"])
    plan.is__same_filesystem = bool(t["is_same_filesystem"])
    dict_mode = {}
    for k ,relative ,mode in self.connection.execute("SELECT k ,relative ,mode FROM placement_mode WHERE transfer_id = ?" ,(id ,)):
      dict_mode.setdefault(k ,{})[bytes(relative)] = mode
    for r in self.connection.execute(
      "SELECT k ,source ,destination ,kind ,dev_source ,ino_source ,is_replace ,dev_replaced ,ino_replaced"
      " FROM placement WHERE transfer_id = ? ORDER BY k" ,(id ,)
    ):
      key_replaced = (r[7] ,r[8]) if r[7] is not None else None
      plan.list_placement.append(Plan.Placement(r[0] ,bytes(r[1]) ,bytes(r[2]) ,r[3] ,(r[4] ,r[5]) ,bool(r[6]) ,key_replaced ,dict_mode.get(r[0] ,{})))
    for r in self.connection.execute(
      "SELECT side ,path ,dev ,ino ,kind ,size ,mtime_ns ,uid ,gid ,mode FROM entry WHERE transfer_id = ? ORDER BY side ,path" ,(id ,)
    ):
      plan.list_fact.append(Fact(r[0] ,bytes(r[1]) ,*r[2:]))
    plan.list_entry_source = [(f.path ,f.key) for f in plan.list_fact if f.side == "source"]
    plan.list_entry_destination = [(f.path ,f.key) for f in plan.list_fact if f.side == "destination"]
    for name in LIST_PATH:
      setattr(plan ,"list_" + name ,[bytes(r[0]) for r in self.connection.execute(
        "SELECT path FROM plan_path WHERE transfer_id = ? AND list = ? ORDER BY seq" ,(id ,name)
      )])
    return plan


def log__write(c ,id ,event ,detail):
  row = c.execute("SELECT COALESCE(MAX(seq) ,-1) + 1 FROM transfer_log WHERE transfer_id = ?" ,(id ,)).fetchone()
  c.execute("INSERT INTO transfer_log VALUES (? ,? ,? ,? ,?)" ,(id ,row[0] ,time__now() ,event ,detail))

def open(filep):
  """The record at filep, made when absent."""
  return Record(filep)

def directory__fsync(fd):
  """Makes a directory's entries durable."""
  fd_list = os.open(f"/proc/self/fd/{fd}" ,os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
  try:
    os.fsync(fd_list)
  finally:
    os.close(fd_list)
