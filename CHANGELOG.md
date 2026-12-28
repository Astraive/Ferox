# Ferox Changelog

## Unreleased

- Established the repository and published the initial design documentation.
- Added a prototype live image with a disk installer, a pinned build and virtual machine tests. See the [guide](docs/guides/build-and-boot-the-first-image.md).
- The live system logs in as the ordinary user `live`, who uses `sudo`, and its accounts, services and files are [reviewed](docs/architecture/live-session.md) on every build.
- The live system's log is limited to 32 MB of memory. Its [write places](docs/architecture/live-state.md) and [terminal](docs/architecture/live-terminal.md) are reviewed on every build.
- Accepted Arch Linux, from the package snapshot of 15 December 2026, as the base of the first image. See the [input policy](docs/architecture/image-input-policy.md).
- Image builds check their disk and environment first, can go on after a stop, and give a result its name in one step. Every pull request that touches the image builds it on two computers and [compares the bytes](docs/architecture/clean-builds.md).
- The live initramfs holds only the drivers that the start needs, is about 26 MB smaller, and is [checked](docs/architecture/early-boot.md) on every build.
- Every image has an identity of its own, by which it finds its medium. Its [root](docs/architecture/image-root.md) is accounted for path by path and tried before it is packed, and its [medium](docs/architecture/image-medium.md) is planned before it is written.
- A build stops when a boot loader has a setting that nobody approved, when the medium holds a second root, or when it would start only from a disc and not from a USB drive.
- The live medium [checks its packed root](docs/architecture/live-root.md) at each start, and stops with a reason when its medium is absent, doubled, changed or damaged. Archiso's options for a store on a disk have no effect any more, and `verify=y` stops the start. Each stage prints a line with the start that it belongs to, and the running system confirms the last one.
- `ferox-status` says which optional parts of Ferox a system has. Nothing asks for them before.
- The installer carries out exactly the plan that it showed, stops when the disk has changed since, and compares the copy with the image before it calls the system installed. A disk with an unfinished installation says so when it starts. See [where an installation writes](docs/architecture/installed-system.md).
- `ferox-restore` takes, lists, restores and deletes snapshots, shows the effect first, and can undo a restore. It works in the installed system and from the live medium, and the boot menu can start a snapshot without changing it. See [what a restore takes back](docs/architecture/rollback-boundary.md).
- The installer asks for the keyboard, the language and the time zone, can add a boot entry with `--boot-entry`, and takes an old part of a storage set with `--erase-set-member`. Long steps say that they go on.
- An installed system that does not start asks for the first user's password and opens a root shell. The steps to get a system back are in `/usr/share/ferox/recovery.txt`, on the live medium too.
- Started the [Rust workspace](docs/architecture/rust-workspace.md) with `ferox-core` and `feroxctl`. `feroxctl status` says what a system is made of and changes nothing. It is not in the image yet.
- `ferox-core` has the types for every later change of a system: plans with a fingerprint, approvals for one use, locks, and [records](docs/architecture/rust-workspace.md#changing-a-system) that survive a crash and a restore. `ferox-api` has the local protocol, and `feroxctl` speaks it. Nothing changes a system with them yet.
- `ferox-scud` asks a pinned build of Scud for the installed packages and for what a change would do, and `ferox-updates` holds the conversation about one update. See [what Ferox uses of Scud](docs/architecture/consumer-contract.md). Scud changes nothing for Ferox, and no real build is approved yet.
- `feroxd` carries out approved changes for local callers that the kernel names, and `feroxctl` shows a plan, says yes to it, and explains what became of an operation without its secrets. See [the daemon and its callers](docs/architecture/rust-workspace.md#feroxd-and-its-callers). It has no provider for a real root yet, and is not in the image.
- A finished image is reviewed against its recipe, targets and parts, its receipt names the tools of every stage, and a comparison of two builds says which member, part or region differs and who made it. See [clean builds](docs/architecture/clean-builds.md).

No software releases have shipped.
