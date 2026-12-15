# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Transfer·Journal

Each transfer's journal: the file journal/<transfer id> in the destination
mount's work directory, one JSON object to a line, written with fsync on
the file and its directory at each record, so that a power cut, a crash or a
pulled drive leaves a record of where the transfer was. The records, in
order:

  plan    : the request, and each placement: its source, its place in the
            stage, and its destination
  staged  : every item is in the stage and, for a copy, durable
  commit  : the point after which the transfer is finished rather than undone
  placed  : every item is at the destination
  done    : the source items of a move are deleted, and the stage is empty

The journal file is removed once done is written.
"""

import os ,json

RECORD = ("plan" ,"staged" ,"commit" ,"placed" ,"done")


class Journal:

  def __init__(self ,fd_journal_directory ,id ,fd):
    self.fd_directory = fd_journal_directory
    self.id = id
    self.fd = fd

  def record(self ,name ,**field):
    """Appends a record, and makes it durable before returning."""
    line = json.dumps(dict(record=name ,**field) ,ensure_ascii=True) + "\n"
    os.write(self.fd ,line.encode())
    os.fsync(self.fd)
    directory__fsync(self.fd_directory)

  def close(self):
    if self.fd is not None:
      os.close(self.fd)
      self.fd = None

  def remove(self):
    """Removes the journal file, durably."""
    self.close()
    try:
      os.unlink(self.id.encode() ,dir_fd=self.fd_directory)
    except FileNotFoundError:
      pass
    directory__fsync(self.fd_directory)


def directory__fsync(fd):
  fd_list = os.open(f"/proc/self/fd/{fd}" ,os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
  try:
    os.fsync(fd_list)
  finally:
    os.close(fd_list)

def make(fd_journal_directory ,id ,record_plan):
  """Makes the journal of transfer id, and writes its plan record."""
  fd = os.open(id.encode() ,os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC ,0o600 ,dir_fd=fd_journal_directory)
  journal = Journal(fd_journal_directory ,id ,fd)
  journal.record("plan" ,plan=record_plan)
  return journal

def open__existing(fd_journal_directory ,id):
  """The journal of id, open for further records."""
  fd = os.open(id.encode() ,os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=fd_journal_directory)
  return Journal(fd_journal_directory ,id ,fd)

def read(fd_journal_directory ,id):
  """The records of a journal, in order. A last line cut short by a crash is passed over."""
  fd = os.open(id.encode() ,os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC ,dir_fd=fd_journal_directory)
  with os.fdopen(fd ,"rb") as f:
    text = f.read()
  result = []
  for line in text.split(b"\n"):
    if not line.strip(): continue
    try:
      result.append(json.loads(line))
    except ValueError:
      break
  return result

def list__id(fd_journal_directory):
  """The ids of the journals in a work directory, sorted."""
  fd = os.open(f"/proc/self/fd/{fd_journal_directory}" ,os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
  try:
    return sorted(os.listdir(fd))
  finally:
    os.close(fd)
