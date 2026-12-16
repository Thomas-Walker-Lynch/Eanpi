#!/usr/bin/env -S python3 -B
# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox·Interpreter - the interpreter of the Sandbox instruction language,
of the Eanpi_Test gate.

Started by the gate Eanpi_Test__Gate·Sandbox, with the gate's real and
effective ids, root's, and with the journal on standard input, once the
guard has passed the journal. It executes the journal's instructions, in
Sandbox·LibraryInstruction.py, which check again, as they act, what the
guard checked, and writes to standard error, as <tag>: <message>, a line
for each lasting change it makes. The gate logs the journal's course itself.

When it has played the journal, it writes the journal's result to
descriptor 3, which the gate gives it: a CBOR map of the result's type name
and value, with the descriptors it holds sent beside it; see Man-In-Grey's
Interpreter.write_result. Then it writes one line to standard output,

  interpreter Sandbox journal played

and exits 0. The gate takes the journal as played on that line and that
status together, and on nothing else.

Before it imports anything, it checks that every file it could import, in
its own directory and in Man-In-Grey's beside it, and those directories,
are owned by root or by the effective uid's account, and writable by no
other account.

Usage: Sandbox·Interpreter <command>
  help | -h   print this message (also printed when given no arguments)
  execute     execute the journal on standard input

Exit status: 0 when the journal was played, 1 when execution failed partway,
2 when the journal could not be read or is not well formed.
"""

import sys ,os
sys.dont_write_bytecode = True

import stat
from pathlib import Path

LANGUAGE = "Sandbox"
VERSION = "1"

DIRPA__HERE = Path(__file__).resolve().parent

def dirpa__Man_In_Grey():
  """
  Man-In-Grey's modules: Man_In_Grey/ beside this file where the Eanpi_Test
  gate is installed, or the project's Man-In-Grey dependency where it is promoted.
  """
  installed = DIRPA__HERE / "Man_In_Grey"
  if installed.is_dir():
    return installed
  return (DIRPA__HERE.parent.parent / "shared" / "project-dependency" / "Man-In-Grey" / "Man_In_Grey").resolve()

def trusted_owner__problem(fsnodp__checked):
  "None when path is owned by root or the effective uid's account and writable by no other account"
  try:
    st = os.lstat(fsnodp__checked)
  except OSError as error:
    return f"{fsnodp__checked}: {error.strerror}"
  if st.st_uid not in (0 ,os.geteuid()):
    return f"{fsnodp__checked} is owned by uid {st.st_uid}, neither root nor the effective uid's account"
  if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
    return f"{fsnodp__checked} is writable by group or other accounts"
  return None

def list__importable(dirpa):
  "the directory, everything in it, and what its __pycache__ holds"
  result = [dirpa]
  for each in sorted(dirpa.iterdir()):
    result.append(each)
    if each.name == "__pycache__" and each.is_dir() and not each.is_symlink():
      result += sorted(each.iterdir())
  return result

def say(tag ,message):
  print(f"{tag}: {message}" ,file=sys.stderr)

for dirpa in (DIRPA__HERE ,dirpa__Man_In_Grey()):
  try:
    list__checked = list__importable(dirpa)
  except OSError as error:
    say("refused-to-start" ,f"{dirpa}: {error.strerror}")
    sys.exit(2)
  for each in list__checked:
    problem = trusted_owner__problem(each)
    if problem:
      say("refused-to-start" ,problem)
      sys.exit(2)
sys.path.insert(1 ,str(dirpa__Man_In_Grey()))

try:
  import Language
  import Journal
  import Guard
  import Interpreter
  import Sandbox·Language as language_module
  import Sandbox·LibraryInstruction as library_instruction
  import Sandbox·Guard as guard_program
except ImportError as error:
  say("cannot-start" ,str(error))
  sys.exit(2)


def log(tag ,message):
  print(f"{tag}: {Journal.clean(message)}" ,file=sys.stderr ,flush=True)

def execute():
  try:
    gate_invoking_account = Guard.gate_invoking_account()
  except RuntimeError as error:
    log("cannot-execute" ,str(error))
    return 2
  try:
    language_definition = Language.Definition(language_module.NAME ,language_module.DEFINITION)
  except Language.DefinitionError as error:
    log("cannot-execute" ,str(error))
    return 2
  # While the journal plays, standard output is standard error: the gate reads
  # standard output as the verdict alone, so a line a work function or a
  # program it runs writes there would make the gate refuse the run.
  sys.stdout.flush()
  fd__verdict = os.dup(1)
  os.dup2(2 ,1)
  try:
    status ,result ,list__fd = Interpreter.interpret(sys.stdin.buffer.read() ,language_definition ,library_instruction ,log ,guard_program ,gate_invoking_account)
  finally:
    sys.stdout.flush()
    os.dup2(fd__verdict ,1)
    os.close(fd__verdict)
  if status != 0:
    return status
  if result is not None:
    try:
      Interpreter.write_result(result ,list__fd)
    except OSError as error:
      log("cannot-return-result" ,f"descriptor {Interpreter.RESULT_FD}: {error.strerror}")
      return 2
  sys.stdout.write(f"interpreter {LANGUAGE} journal played\n")
  return 0


# --------------------------------------------------------------------------------
# command line

def print_help():
  print(__doc__.strip())
  return 0

def CLI(argv=None):
  argv = sys.argv[1:] if argv is None else argv
  if not argv or argv[0] in ("help" ,"-h" ,"--help"): return print_help()
  if argv != ["execute"]:
    say("usage" ,f"unknown command {Journal.clean(repr(' '.join(argv)))}; run Sandbox·Interpreter with no arguments for its usage")
    return 2
  return execute()


if __name__ == "__main__":
  try:
    sys.exit(CLI())
  except Exception as error:
    say("failed" ,Journal.clean(f"{type(error).__name__}: {error}"))
    sys.exit(2)
