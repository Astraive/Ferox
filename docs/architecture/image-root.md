# The root of the image

`scripts/build-iso.sh` makes the root in three steps: it installs the locked packages, reviews what is there, and packs exactly that. This page says what each step accepts.

## Before anything is unpacked

`image-root.py plan` reads the file lists of the admitted packages.

- Every package that the profile's list needs gets one step, after the packages that it needs itself. A package that nothing mandatory needs stops the build.
- A directory of several packages keeps all of them in the record. They have to agree on its owner and mode, or [root-files.json](../../image/root-files.json) has to decide.
- A file of two packages is refused, unless it is approved there and has the same content, owner and mode in both. The last one never wins by being last.

pacman then installs the packages with their signatures. An unverified file stops it before it writes the first one, and the root of a stopped build is deleted with its job.

## The review

`image-root.py review` reads the staged root and stops the build when

- pacman installed a package twice, without a step, or before one that it needs;
- a path is from no package, not in the profile and from no step of the build that `root-files.json` names with its producer and its purpose, empty directories included;
- the profile takes the place of a packaged file without a review, or a packaged file is not as its package made it. A review names the properties that may differ, such as the bytes and the time of `/etc/passwd`, and excuses no other;
- the package, version and digest behind a core file or a command cannot be named from the records in the root and the input lock;
- a link leads to something that the root does not have. Links are followed in the inventory of the root, so a file of the building computer never counts;
- a number owns a path and the guest has no name for it, or a path has an extended attribute that is not reviewed with its value;
- a program or a library asks for a library or an interpreter that the root does not have. The finding names the command;
- an account, a member, a password or a personal file is there that no package or profile declares, a name has two records, or a password field is empty. An empty one in `/etc/passwd` opens the account, whatever `/etc/shadow` says. The finding names the file and the line, never the content;
- one of the checks of the [live session](live-session.md), the [live state](live-state.md) or the [live terminal](live-terminal.md) fails.

## What each input is for

The review also gives every locked input a role and a consumer ([roles.py](../../image/ferox_image/roles.py)):

| Role | Which |
| --- | --- |
| boot-critical native artifact | A package that the start needs. The start is followed from the kernel, the hooks in mkinitcpio's `HOOKS`, the declared files of the initramfs, the units that systemd starts by itself with their programs, and the login: to each interpreter and library, to the package of each file, and to the packages that these need. |
| optional Scud or Glint integration | A package whose name [input-roles.json](../../image/input-roles.json) gives to one of them. The first image has none. |
| inert payload | Everything else in the image. Its consumer is the package that needs it, or the list of the profile. |
| build tool | A package of the build system. It is not in the image. |

When the start leads to an optional package, the build stops with `boot-needs-optional` before it packs the root. The finding names the file, such as a boot hook, and what it asks for. A hook counts as soon as mkinitcpio's configuration in the root lists it, also when nobody declared it in [early-boot.json](../../image/early-boot.json). The way out is a native replacement or a new decision, never another role for the package.

`scripts/check-live-root.py` follows the start of a finished image with and without made-up packages of Scud and Glint beside the native ones, and once with one more boot hook, which only Scud's shell could read. Both decisions are in [base-input-split-comparison.json](../../tests/boot/observed/base-input-split-comparison.json), and on a small root in the record of [BRG-001](../../tests/evidence/records/brg-001.json).

## The ledger

The ledger with the owner of every path, the locked package behind each core file and command, the roles of the inputs, the links, the libraries, and the sheet of packages, commands and services is in `contents.json.gz` of the result.

Then everything that the build wrote gets the time of its source, and the inventory is frozen. A second run of this step finds nothing to do. With any finding it does not touch the root.

`image-root.py start` logs the live user in to the staged root, under a layer in memory, without network, and starts each command of [live-terminal.json](../../image/live-terminal.json). No kernel or service of the image runs there. The virtual machine tests do that.

For a separate, read-only footprint observation of a quiescent staged root, run
`python3 scripts/check-root-footprint.py ROOT --frozen FROZEN --ledger LEDGER` with the matching files from the review. The command compares the exact frozen inventory and checks the coverage and shape of the supplied path origins; it rechecks the names in each observed directory and the path stats, and refuses a mismatch or observed drift. Its report identifies those input bytes and the procedure files. It does not add fields to the frozen inventory, the packing comparison or build receipt.

The report sums each regular path's `st_size` as logical path bytes. Each distinct device/inode contributes its logical bytes and `st_blocks * 512` as an allocated estimate once, even when several hard links name it. Equal content on independent inodes still contributes separately. Path origins from the ledger and numeric user/group identify the logical owner groups; an inode shared by paths with different origins belongs once to their combined origin group. The content groups also distinguish the number of paths from the number of inodes. These estimates exclude directory, symlink, other special-file and filesystem metadata costs. They do not measure shared physical extents, reflinks, compressed image size or a running guest. The supplied records and staged observation are not candidate approval, and the command requires an isolated, unchanged tree, not an atomic snapshot of a live filesystem.

## The packed root

[packed-root.json](../../image/packed-root.json) has the format and why it was chosen, and every setting of `mksquashfs`.

| Format | Early reader | Keeps | |
| --- | --- | --- | --- |
| SquashFS, zstd | in the kernel and the initramfs | all that the root needs, but no access control lists | selected |
| SquashFS, xz | the same | the same | eligible; slower |
| EROFS, zstd | in the kernel, not in the initramfs | access control lists too | eligible; another start and installer |
| SquashFS, lzma | none in Linux | | excluded, whatever its size |
| tar, zstd | none: no file system | | excluded |

`image-root.py packed` stops the build when

- the staged root is not the frozen one any more;
- the packed root, unpacked again, differs from the frozen inventory in a path, a byte, an owner, a mode, a time, a link or an attribute, or has another number of files. The one known loss is access control lists, as [clean builds](clean-builds.md) says; or
- the writer is another version, its own list of options has one that nobody reviewed, mkarchiso called it with another option than the review has, or the superblock does not say what the review says.

The build receipt has the fingerprint of the settings and the digests before and after.

`compare-packing.py` packs a root with each eligible SquashFS format and with one and four processors. The number of processors does not change a byte, so the build does not fix it. Runs with another root, computer or setting are refused as a comparison.

[One run on a hosted computer](../../tests/toolchain/observed/packing-comparison.json) packed the programs of the build root, 274 MB. zstd made 99 MB of it, and unpacking took 0.6 seconds of processor time. xz made 84 MB, and that took 3.8 seconds. Another root or computer gives other numbers.

## Evidence

On small roots, with the same code: [OSB-190](../../tests/evidence/records/osb-190.json), [OSB-192](../../tests/evidence/records/osb-192.json), [OSB-193](../../tests/evidence/records/osb-193.json), [OSB-194](../../tests/evidence/records/osb-194.json), [OSB-195](../../tests/evidence/records/osb-195.json), [OSB-196](../../tests/evidence/records/osb-196.json), [OSB-197](../../tests/evidence/records/osb-197.json), [OSB-198](../../tests/evidence/records/osb-198.json), [OSB-199](../../tests/evidence/records/osb-199.json), [OSB-202](../../tests/evidence/records/osb-202.json), [OSB-204](../../tests/evidence/records/osb-204.json), [OSB-210](../../tests/evidence/records/osb-210.json), [OSB-169](../../tests/evidence/records/osb-169.json), [SYS-012](../../tests/evidence/records/sys-012.json), [OSB-211](../../tests/evidence/records/osb-211.json), [OSB-218](../../tests/evidence/records/osb-218.json).

With the pinned build tools: [OSB-191](../../tests/toolchain/records/osb-191.json), [OSB-208](../../tests/toolchain/records/osb-208.json), [OSB-209](../../tests/toolchain/records/osb-209.json), [OSB-212](../../tests/toolchain/records/osb-212.json), [OSB-213](../../tests/toolchain/records/osb-213.json), [OSB-214](../../tests/toolchain/records/osb-214.json).

With the same tools, OSB-200, OSB-216 and OSB-217: [media-boot-paths.json](../../tests/toolchain/packages/media-boot-paths.json).

Of a real image: the [reviewed root and its first start](../../tests/boot/observed/live-root-receipts.json), and the packed root read in a virtual machine, with [BIOS](../../tests/boot/observed/payload-bios-receipts.json) and [UEFI](../../tests/boot/observed/payload-uefi-receipts.json).

## Limits

Libraries that a program opens by itself while it runs are not seen. A review says why something is there; it does not say that it is safe.
