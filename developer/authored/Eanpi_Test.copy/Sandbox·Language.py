# -*- mode: python; coding: utf-8; python-indent-offset: 2; indent-tabs-mode: nil -*-
"""
Sandbox·Language - the language definition of Sandbox, the instruction
language of the Eanpi_Test gate.

Data only; see Man-In-Grey's Language.py for its form. Each instruction is a
request at the level of the work Eanpi's Mount tests need from root, done in
the sandbox of the gate invoking account and nowhere else. No instruction
takes a path outside the sandbox, a file system type, a mount option, an
account name of the composer's choosing, a uid, or a program to run; where
an instruction makes something, the interpreter chooses its name.

  sandbox__mount(>mount)
                       makes mount_<k> in the sandbox and a FUSE mount on it,
                       and writes its path and /dev/fuse descriptor to mount
  sandbox__unmount(path)
                       ends a mount sandbox__mount made for this account, and
                       removes its mount point
  account__make(>account)
                       makes a temporary account, and writes its name, uid
                       and gid to account
  account__make_joining(account_name ,>account)
                       the same, the new account joining the group of the
                       temporary account named
  account__stand_in(account_name ,>stand_in)
                       starts the stand-in under the temporary account named,
                       and writes its socket to stand_in
  sandbox__clear(>clear)
                       kills the processes of this account's temporary
                       accounts, ends its mounts, deletes the accounts, and
                       writes what it did to clear
"""

NAME = "Sandbox"

DEFINITION = {
  "list__type": [
    ["path" ,"text"]
    ,["account_name" ,"text"]
    ,["mount" ,["dictionary" ,["path" ,"text"] ,["fuse" ,"descriptor"]]]
    ,["account" ,["dictionary" ,["name" ,"text"] ,["uid" ,"integer"] ,["gid" ,"integer"]]]
    ,["stand_in" ,"descriptor"]
    ,["clear" ,["dictionary" ,["count_of__process" ,"integer"] ,["count_of__mount" ,"integer"] ,["count_of__account" ,"integer"]]]
  ]
  ,"list__format": [
    ["format__mount" ,["out" ,"mount"]]
    ,["format__unmount" ,["in" ,"path"]]
    ,["format__account_make" ,["out" ,"account"]]
    ,["format__account_make_joining" ,["in" ,"account_name"] ,["out" ,"account"]]
    ,["format__stand_in" ,["in" ,"account_name"] ,["out" ,"stand_in"]]
    ,["format__clear" ,["out" ,"clear"]]
  ]
  ,"list__result": ["mount" ,"account" ,"stand_in" ,"clear"]
  ,"map__instruction": {
    "sandbox__mount": "format__mount"
    ,"sandbox__unmount": "format__unmount"
    ,"account__make": "format__account_make"
    ,"account__make_joining": "format__account_make_joining"
    ,"account__stand_in": "format__stand_in"
    ,"sandbox__clear": "format__clear"
  }
}
