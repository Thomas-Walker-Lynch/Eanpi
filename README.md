# Eanpi

A file system that moves or copies a group of files between two directory trees as one atomic operation.

Eanpi is served through FUSE by one program, `Eanpi_server`. It presents each directory tree it is given, a **store**, at a mount point, with the owners of the files translated on the way. Because every open, read, write and rename in its mounts passes through the server, the server can make those that touch a transfer wait until the transfer is over. A program then sees the files as they were before the transfer or as they are after it, and never part way.

Eanpi is the file system of [Account-Tree](https://github.com/Thomas-Walker-Lynch/Account-Tree), which makes light containers from Linux accounts. Every Account-Tree home is an Eanpi mount, and every transfer of files between accounts is made by Eanpi. The two are built for each other: Eanpi takes its storage layout from Account-Tree.


## The problem

A person selects some files in one account and moves them to another. Done by `cp` and `mv`, that is a long series of separate steps, and other programs run between them:

1. An editor saves a file after it was copied and before the original is deleted, and the save is lost.
2. A program reads the destination while half of the files have arrived.
3. A program holds a file open while its owner changes, and goes on writing to a file that now belongs to another account.
4. The power fails, or the drive is pulled out, and some files are on one side, some on the other, and some on neither.

[Account-Tree's design](https://github.com/Thomas-Walker-Lynch/Account-Tree/blob/branch_core-developer/document/design_Account-Tree.html) lists 34 such issues, and the other means that were examined, among them freezing the programs, `fanotify`, snapshots and read-only mounts. It gives the reason each falls short.


## How a transfer works

1. **Hold.** The server stops answering requests on the source and destination mounts, finds every entry the transfer touches, and then holds only the requests that touch those. The rest of each mount goes on working. A program that makes a held request waits, as it would on a slow disk.
2. **Check.** The transfer is refused, with nothing changed, when a program has one of the files open, when either side's account could not have done its part itself, when a name is taken at the destination, or when there is no room, among other reasons. The refusal names each file, and for an open file the program that holds it.
3. **Stage.** The files are made ready in a directory of the server's own on the destination's storage. A move within one file system is a rename. A copy shares its data blocks with the original where the file system can, as btrfs does.
4. **Place.** Each file is given its new owner and renamed into the destination. An entry it replaces is exchanged with it in one step, and kept until the end.
5. **Finish.** Only now is anything deleted: the replaced entries, and the source of a move between file systems. Until this point the transfer can be cancelled and undone.
6. **Release.** The waiting requests are answered in the order they came, against the files as they now are.

Each step is recorded in an SQLite database on the storage before the next begins. After a power cut, a crash or a pulled drive, the server reads the record when the storage is mounted again, compares it with what is on the disk, and undoes the transfer or finishes it. What it cannot decide safely it leaves for a person.


## What a mount does

1. **Translates owners.** Files on a storage carry the uids of that storage's own numbering. Each mount has an id map from those to the uids of this system, so a drive can be plugged into any machine and its files belong to the right accounts there.
2. **Leaves permission to the kernel.** The kernel checks each request against the translated owner, the group and the mode, as it does on any file system.
3. **Is mounted `nosuid` and `nodev`.**

The kernel is told to cache nothing it would answer from, as an answer from a cache cannot be held. The cost is speed: file operations in an Eanpi home are slower than on the file system below it.


## Requirement

1. Linux with FUSE (`/dev/fuse`) and kernel 5.6 or later, for `openat2`.
2. Python 3. Eanpi uses the standard library alone, and speaks the FUSE protocol directly, so `libfuse` is not needed.
3. Root, to run the server. The control socket accepts root alone.

Eanpi is developed and used on Arch Linux, with btrfs.


## Building

Eanpi is a project on the [Harmony](https://github.com/Thomas-Walker-Lynch/Harmony) skeleton: work is done in roles, each entered with `./setup <role>`, and what the developer builds is promoted into `consumer/`.

```
git clone https://github.com/Thomas-Walker-Lynch/Eanpi.git
cd Eanpi
./setup developer
build Eanpi
promote write
exit
```

This puts the server and its command in `consumer/Eanpi/`.


## Using it with Account-Tree

There is nothing to run by hand. Account-Tree's installer takes Eanpi from `consumer/`, installs it under `/usr/local/lib/Account-Tree/Eanpi`, and starts the server with a systemd unit, `Account-Tree_Eanpi.service`. Account-Tree then mounts each home, and a person asks for a transfer from its file window or with `Account-Tree file copy` and `Account-Tree file move`. See the Install section of [Account-Tree's README](https://github.com/Thomas-Walker-Lynch/Account-Tree#install).


## Trying it alone

The commands below make two stores in `/srv/try`, mount them, and move files from one to the other. Run them under root, on a machine for testing, in `consumer/Eanpi`. A server started on a socket of its own does not disturb one that Account-Tree is running.

Start a server:

```
mkdir -m 0700 /run/Eanpi-try
./Eanpi_server run socket /run/Eanpi-try/control.sock &
eanpi(){ ./Eanpi socket /run/Eanpi-try/control.sock "$@"; }
```

Make the stores, in the place Account-Tree keeps homes on a storage. On the disk, the files of `ann` belong to uid 70001 and those of `bob` to 70002:

```
R=/srv/try
D=$R/home/Account-Tree/account-data
mkdir -p $D/ann/photo $D/bob/inbox $R/ann $R/bob
echo hello > $D/ann/letter.txt
chown -R 70001:70001 $D/ann
chown -R 70002:70002 $D/bob
```

Mount them. Here uid 70001 on the disk is shown as 1001, and 70002 as 1002:

```
eanpi mount $D/ann $R/ann owner 70001 70001 uid 70001 1001 1 gid 70001 1001 1 storage $R
eanpi mount $D/bob $R/bob owner 70002 70002 uid 70002 1002 1 gid 70002 1002 1 storage $R
```

Hold a file open, and try to move it. Among the lines printed is the reason for the refusal:

```
sleep 60 < $R/ann/letter.txt &
eanpi transfer try-1 move $R/ann letter.txt photo to $R/bob inbox
```

```
refused    attached      letter.txt  (by sleep, pid 669, under root (uid 0), through /srv/try/ann)
```

Once `sleep` has ended, or is killed, the same transfer is made under a new id, and `ls -ln $R/bob/inbox` shows the files belonging to 1002:

```
eanpi transfer try-2 move $R/ann letter.txt photo to $R/bob inbox
```

```
placed     letter.txt -> inbox/letter.txt
placed     photo -> inbox/photo
```

Stop the server, which ends its mounts, and clean up:

```
eanpi stop
rm -r /srv/try /run/Eanpi-try
```

`./Eanpi help` lists every command. A name already taken at the destination is refused, unless the transfer is given `replace`, `rename` or one of the `merge-` options after the destination.


## Testing

The tests employ [Mosaic](https://github.com/Thomas-Walker-Lynch/Mosaic), linked as `shared/project-dependency/Mosaic.init` describes, and are run by `test_all run` in the tester role.

1. Most run under an ordinary account, with no mount. They include a transfer stopped between any two of its steps, and a recovery stopped between any two of its own.
2. The Sandbox and Mount tests use real mounts and other accounts. They reach those through a gate that allows the tests' few privileged operations and nothing else, so the test suite is never given root. The gate is made with [Man-In-Grey](https://github.com/Thomas-Walker-Lynch/Man-In-Grey); [how-to_install-test-gate.html](tester/document/how-to_install-test-gate.html) says how to build and install it. Until it is installed these tests fail, and the test log says why.


## Document

1. [design_Eanpi.html](document/design_Eanpi.html): the design: mounts, holds, the transfer, its checks and options, the records, recovery, the control socket, and what each pass added.
2. [design_test-sandbox.html](document/design_test-sandbox.html): how the tests run without root.
3. [how-to_install-test-gate.html](tester/document/how-to_install-test-gate.html): installing the test gate, and what each refusal means.
4. [introduction_Harmony.html](document/introduction_Harmony.html): the project's layout, roles and tools.

The documents are written in RT Style, HTML that renders in a browser; GitHub shows their source. To read one, clone the project and open it locally.


## State of the project

Eanpi follows its standard 0.1, and has served every home on its author's machine since December 2026. `Eanpi version` prints the version, whose last number counts the changes applied.

Not built yet:

1. A queue of transfers, with the server's own database. The server makes one transfer at a time, given to it whole.
2. A panel in Account-Tree for a transfer that waits for a person. The command `Eanpi recover` does it for now, with `complete`, `rollback` or `keep`.
3. Keeping the mounts while the server restarts. A program with a file open when the server stops gets an error until it opens the file again.

The chapter Left for later of the design gives the rest. Further on, Eanpi is to grow into a file system organized by the properties of files, beginning with the shares between accounts, in place of Unix groups.


## The name

S. R. Ranganathan's Colon Classification describes a subject by five facets: Personality, Matter, Energy, Space and Time. Eanpi is their second letters.


## License

MIT; see [LICENSE](LICENSE).
