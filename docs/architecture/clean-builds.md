# Clean builds

`scripts/build-iso.sh` makes the image. This page says how one build stays apart from every other, what it takes from the computer it runs on, and how two builds are compared.

## Directories

| Area | Holds | Lifetime |
| --- | --- | --- |
| `WORK/cache` | Locked inputs, by their digest. Nothing that a build made can be stored there or asked for. | Kept for later builds |
| `WORK/job-...` | One build: `inputs`, `root` (the build system) and `build` (what it assembled), with `job.json` | Deleted at the end, also after a failure |
| `.OUTPUT.part-...`, beside `OUTPUT` | The result while it is collected | Renamed to `OUTPUT`, or deleted |
| `OUTPUT` | The whole result | Yours. A build never changes or replaces one. |

A build is refused before its first file when

- `WORK`, `OUTPUT` and `image/` are not apart, with links followed, or `OUTPUT` holds something;
- the disks have too little space: the estimate from the lock is printed, about 7 GB with the result;
- the file system of `WORK` does not keep links, owners, modes, capabilities, times or the case of names; or
- the computer's clock is earlier than the package snapshot.

The build stage sees the packages and the build system read-only and can write only to its own `build` directory. No stage has a network.

`OUTPUT` appears in one step after its checksums were compared and its files were written to the disk. Whoever finds the directory has all of it. After a hard kill, a `job-...` or `.part-` directory can remain. Nothing uses it; delete it.

## Environment

[build-environment.json](../../image/build-environment.json) lists every setting that a build may see, for the script and for the programs in the build root. The script starts itself again with only those. Other settings of the caller have no effect: language, time zone, `PATH` and options for tools. Proxy settings pass through, because the acquisition may need them. A setting that a stage needs and nobody named stops the build, by name and without any value.

`SOURCE_DATE_EPOCH` is the date of the package snapshot in `image/inputs.json`. A missing date stops the build. The clock of the computer never takes its place.

## Go on after a stop

With `--resume`, a build that stops keeps its job directory, and the next run with `--resume` continues it.

- The stages `inputs`, `prepare` and `build` are recorded in this order, each with the digest of the inventory of what it made.
- The next run compares those digests, then starts with the stage after the last one that is whole and unchanged. The work of an unfinished stage is deleted; its log stays as `stopped-...log`.
- The disk check runs after that, and leaves out what the whole stages already hold.
- The job's identity covers the lock, the recipe and its order, the toolchain, the profile and the builder's own files. If one of them changed, a new job starts from nothing, and of the older one only the record and the logs stay.

The receipt of such a build says `"resumed": true`. It never counts as a clean build.

## What is normalized

| Property | Rule |
| --- | --- |
| Order | The bytes of the names, under every locale. Names that differ only in case or in how a letter is composed stay apart. The EFI partition is filled by name too: `mcopy` alone takes the entries of a directory as the build computer's file system gives them, which differs between computers. |
| Times | Files of the repository get `SOURCE_DATE_EPOCH`, and so does everything in the root with a later time, before it is packed. Earlier ones, those of the packages, stay. |
| The medium | Every file and directory of the ISO has `SOURCE_DATE_EPOCH`, by a command for xorriso in `image/chroot-build.sh`. The date of the volume itself holds the medium's [identity](image-medium.md). |
| Left out | `ldconfig` keeps the inode numbers and times of libraries in a file that no program needs. A hook of the profile deletes it. |
| Owner | Files of the repository belong to the guest's root, by the number in [live-session.json](../../image/live-session.json). A name that the guest does not have is refused; the builder's accounts are not looked at. |
| Mode | Files of the repository get 0644, or 0755 for programs and directories. The caller's umask has no effect. |

Files of packages are never normalized. The build compares each one with its package's own record: bytes, link, owner, mode and time. [root-files.json](../../image/root-files.json) lists those that a hook changes, with a reason and the properties that may differ.

## What is in the image

The [root](image-root.md) and the [medium](image-medium.md) are each reviewed before the next step uses them. [media-layout.json](../../image/media-layout.json) is the plan of the medium: one packed root, the files for starting, and records. A build stops when

- the medium lacks a planned file or has another one, or a second packed root;
- a boot entry looks for its medium by a device or a label, or by another identity than this medium's; or
- the packed root, unpacked again, differs from the one it was made from in a path, a byte, an owner, a mode, a time or an attribute. The one known loss is access control lists, which squashfs does not have; `contents.json.gz` names the paths, and systemd-tmpfiles sets the lists again at each start.

The result holds `contents.json.gz` with every path of the root and its owner, the digests of the boot files and the data of the medium.

```sh
python3 scripts/image-contents.py verify build/image       # the files against the receipt, the receipt against the lock
python3 scripts/image-contents.py review build/image       # the same, and the receipt against this checkout and the ISO's parts
python3 scripts/check-evidence.py build/image RECEIPT...   # which test receipts are about exactly this image
python3 scripts/check-evidence.py --earlier BUILD_RECEIPT build/image RECEIPT...
                                                           # which receipts of an earlier build still hold, and which to repeat
```

`review` is for the commit that the image was built from. It refuses a result when

- its receipt names another lock, recipe, toolchain, profile or builder than the checkout, or does not agree with itself about them;
- a row that [targets.json](../../image/targets.json) includes is not among its targets, its firmwares or the entries of its medium, or it claims a row that is excluded; or
- the root or a boot file, read from the ISO again, is not the one of the receipt and of `contents.json.gz`.

The receipt also names the tools of each stage with their versions, from [build-stages.json](../../image/build-stages.json). A build stops when a program of the recipe is not in that table, or when it did not measure one that is.

A file that the build or the profile writes may not hold the path of the work directory or of the checkout. The refusal names the file and the kind of path, not the path. The path of the build root, `/srv/ferox`, is the same on every computer: the build only lists the files that hold it. Files of packages are not searched, and neither is what is compressed, such as the initial archive; there only the comparison of all bytes helps.

An image that was built from a changed checkout, or without a commit, has no eligible receipts. A test receipt with the right name but another digest, commit, target or test procedure is not eligible. An eligible one still needs a reviewer. `--earlier` keeps the receipts of an earlier build only when it made the same bytes from the same inputs, so a commit that changes only text voids nothing. Another image voids all of them; the parts that changed are named. Kept or not, the check also stops when a virtual machine is not the one that the [evidence matrix](target-contract/boot-and-recovery-evidence-matrix.md#f1-targets) names.

## Two builds

The [image workflow](../../.github/workflows/image-job.yml) builds the image on two separate computers, which share only the verified inputs, and compares the results:

```sh
python3 scripts/image-contents.py compare FIRST SECOND
```

First the two receipts have to be an eligible pair: two runs, each from nothing, with the same inputs, settings and tools. One run offered twice is a duplicate. A receipt that lacks one of these, or the digest of its image, blocks the pair: there is no answer yet. What may differ is listed and not judged: whether the inputs were there from an earlier download, and the tools of the two computers.

Only equal digests of two independent clean builds are a match. Otherwise the report names every difference in its layer: the inputs, the entries of the root, the boot files, the data of the medium, and the blocks of the ISO. It also says

- whether the inputs were other ones, or the build does not repeat with the same ones;
- whether the packed roots are equal, or the first member that differs, its fields and the step that made it;
- the same for the kernel and for the initial archive, each by itself, with the members of the archive that differ; and
- which parts of the medium differ, with their place, their writer, and whether they are payload or the medium's own data.

Naming the cause does not make it a match: the status stays `unresolved`, and the workflow fails. `image-contents.py dossier BEFORE AFTER --correction TEXT` puts a comparison that found a difference beside a later one. It stays open until two new builds have the same bytes. New means that both finished after the two that differed. The build under a clock that is ahead is compared with `--clock-ahead`, so the report has its real time.

The workflow also builds a second time in one computer in another directory, under other settings, language, time zone and umask and with the clock nine days ahead, and stops builds that lack a package or a boot loader's entry, that hit a failing command, and that are killed while the image is assembled.

## Evidence

Miniature builds with the same code: [BLD-006](../../tests/evidence/records/bld-006.json), [BLD-016](../../tests/evidence/records/bld-016.json), [BLD-018](../../tests/evidence/records/bld-018.json), [OSB-061](../../tests/evidence/records/osb-061.json), [OSB-062](../../tests/evidence/records/osb-062.json), [OSB-065](../../tests/evidence/records/osb-065.json), [OSB-066](../../tests/evidence/records/osb-066.json), [OSB-067](../../tests/evidence/records/osb-067.json), [OSB-069](../../tests/evidence/records/osb-069.json), [OSB-070](../../tests/evidence/records/osb-070.json), [OSB-207](../../tests/evidence/records/osb-207.json), [IMG-005](../../tests/evidence/records/img-005.json), [VER-005](../../tests/evidence/records/ver-005.json), [BLD-014](../../tests/evidence/records/bld-014.json), [OSB-068](../../tests/evidence/records/osb-068.json), [OSB-243](../../tests/evidence/records/osb-243.json), [OSB-244](../../tests/evidence/records/osb-244.json), [OSB-245](../../tests/evidence/records/osb-245.json), [OSB-247](../../tests/evidence/records/osb-247.json), [OSB-248](../../tests/evidence/records/osb-248.json) and [OSB-249](../../tests/evidence/records/osb-249.json).

With the pinned build tools, on small files: [BLD-008](../../tests/toolchain/records/bld-008.json), [BLD-009](../../tests/toolchain/records/bld-009.json), [BLD-010](../../tests/toolchain/records/bld-010.json), [BLD-015](../../tests/toolchain/records/bld-015.json), [IMG-004](../../tests/toolchain/records/img-004.json), [OSB-063](../../tests/toolchain/records/osb-063.json), [OSB-064](../../tests/toolchain/records/osb-064.json), [OSB-203](../../tests/toolchain/records/osb-203.json), [OSB-205](../../tests/toolchain/records/osb-205.json), [OSB-206](../../tests/toolchain/records/osb-206.json), [OSB-246](../../tests/toolchain/records/osb-246.json), [OSB-250](../../tests/toolchain/records/osb-250.json), [OSB-251](../../tests/toolchain/records/osb-251.json), [OSB-252](../../tests/toolchain/records/osb-252.json), [OSB-253](../../tests/toolchain/records/osb-253.json), [OSB-254](../../tests/toolchain/records/osb-254.json), [OSB-255](../../tests/toolchain/records/osb-255.json) and [OSB-256](../../tests/toolchain/records/osb-256.json).

Of whole images: [the receipt of two builds on separate computers](../../tests/boot/observed/two-builds-receipts.json).

## Limits

Both computers were hosted Linux machines of one kind. Another processor, host system or file system may still show a difference, and so may a change of the packages. Equal bytes say that the build repeats; they say nothing about whether the packages were built from their sources.
