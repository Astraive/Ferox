# Where an installation writes, and what it leaves out

**Status: three points are the owner's decision, the rest are technical choices made by Claude.** [The end](#who-decided-what) keeps the two apart. This describes what [`ferox-install`](../../image/profile/airootfs/usr/local/bin/ferox-install) does today (ticket [INS-001](https://github.com/Astraive/Ferox/issues/475); the drafts `INS-001` and `INS-004`).

## The written places

An installation uses one whole disk. These are all the places that it writes, and nothing else:

| Place | What is there | Who owns it afterwards | Why |
| --- | --- | --- | --- |
| Bytes 0 to 439 of the disk | GRUB's first stage | GRUB, by `grub-install` | A BIOS starts it. Zeros on a disk with 4096-byte sectors, which a BIOS cannot start. |
| The rest of sector 0, the sectors after it, and the last sectors of the disk | The protective table, and both copies of the GPT | Whoever partitions the disk | UEFI and Linux find the partitions by them. |
| Partition 1, `ferox-bios`, 1 MiB | GRUB's core for BIOS, without a file system | GRUB, by `grub-install` | A GPT has no other room for it. Always made, so that every disk has the same numbers. |
| Partition 2, `ferox-efi`, 512 MiB, FAT32 | `/EFI/ferox/grubx64.efi`, and the same program as `/EFI/BOOT/BOOTX64.EFI` | GRUB, by `grub-install` | UEFI starts the second one when the computer has no entry for the disk. |
| Partition 3, `ferox-root`, the rest up to the last whole MiB | One Btrfs file system | The installed system | See the subvolumes. |
| `@`, mounted at `/` | The files of the image, with [these differences](../../image/profile/airootfs/usr/share/ferox/installed-differences.txt) and without [the live system's own files](../../image/profile/airootfs/usr/share/ferox/live-only.txt). Kernel, initramfs and boot menu are in `/boot`. | pacman, for the files of packages; the person, for settings | A snapshot of `@` holds a system together with its kernel. |
| `@home`, mounted at `/home` | The first user's files | The users | Stays when the system goes back. |
| `@log`, mounted at `/var/log` | The logs | The system | A restored system keeps the log of what went wrong. |
| `@snapshots`, mounted at `/.snapshots` | The read-only snapshot `installed` | The administrator | Kept outside `@`, or a snapshot would be part of what it restores. |

Before it writes the new table, an installation removes the signatures of the old file systems and overwrites the first 2 MiB. Other old data stays in the free space until something else is written there: installing is not a way to erase a disk for good.

Not written: any other disk, and, without `--boot-entry`, the computer's own list of boot entries. If the firmware prefers another system, the person chooses the disk in the firmware's menu. With `--boot-entry`, one entry for `/EFI/ferox/grubx64.efi` is the very last thing that is written, after the disk is finished. The disk therefore starts by the default path whether the firmware takes the entry or not.

An unused part of a storage set (RAID, LVM, ZFS, bcache, or Btrfs on several disks) is refused unless `--erase-set-member` is given. A part that is in use is always refused.

The disk is unfinished until the last write. Until then `/boot/grub/grub.cfg` says so instead of offering a menu, and the preview of a later run recognises it. The last write puts the real menu in its place, after everything else was flushed and [compared with the image](#how-it-is-checked).

## The alternatives

| | This layout | Two root partitions, A and B | ext4, with `/boot` of its own |
| --- | --- | --- | --- |
| Space | One system, and what changed in each snapshot | Twice the space for the system, reserved from the start | One system |
| Going back | Any snapshot, by a new subvolume | Only the other one of two | Not without a backup |
| Kernel and system | In one snapshot | In one partition | `/boot` does not go back with `/` |
| A later change | A subvolume is one command and a line in `fstab` | Sizes are fixed when the disk is partitioned | Moving a partition |
| Risk | Depends on Btrfs, and all snapshots share its faults | Needs an update tool that does not exist yet | The simplest and best known |

The first column is built. One whole disk is the owner's decision, Btrfs a technical choice, because F2 asks for a restore, and the other two either need a tool that Ferox does not have or cannot restore. A second Btrfs subvolume for `/var/lib` was left out on purpose; see [what a restore takes back](rollback-boundary.md).

## If the layout changes later

Installed systems keep the layout that they have. `/var/lib/ferox/installation` names it in the form of the plan, so that a tool can tell which one it has in front of it. New subvolumes can be added to an existing system. The size and order of the partitions cannot be changed without moving data. The names `@` and `@snapshots` are part of the restore steps, so a change of them needs new steps for the systems that have them.

## Encryption, dual boot, language and profiles

Of these, F2 offers only the language, the keyboard and the time zone. The [guide](../guides/build-and-boot-the-first-image.md#install-it) says so.

| Option | Need | Risk to existing data, and effect on a restore | Choice |
| --- | --- | --- | --- |
| Encrypted disk | A lost or stolen computer gives its files away. | A forgotten passphrase loses everything. The passphrase is asked for before a snapshot can be chosen, and GRUB or the initramfs has to open the disk. | Not in F2. Decide in F5, together with Secure Boot, since both change the start. |
| Dual boot on one disk | Trying Ferox beside another system. | The highest of all: existing partitions would have to be shrunk. | Decline for now. Use a disk of its own, which is never touched by the other installation. |
| Language, keyboard and time zone | A password typed on another keyboard, and local time. | None. These are files in `/etc` and go back with `/`. | In F2, as `INS-017`: the installer asks, and Enter takes UTF-8 English, a US keyboard and UTC. |
| Choosing profiles, which the [vision](../product/vision.md) wants in the installer | A system for a purpose. | None before profiles exist. | [F4](../project/management/planning/milestones.md#f4--profiles--portability). |
| A portable system with encrypted storage, also in the vision | Working from a USB drive. | An installation onto a USB disk works today, without encryption. | With encryption, in F5. |

## A shell when the system does not start

Root is locked, so the rescue shell of systemd refuses to open: "the root account is locked". These are the ways that were compared (`REC-011`):

| Way | For | Against |
| --- | --- | --- |
| A password for root, chosen when installing | It is what systemd expects. | A second password that is used once in years, and forgotten by then. It also opens every ordinary login as root. |
| An open shell without a password | Nothing to forget. | Whoever can make the start fail, or reaches the serial line, is root. |
| **The first user's own password** | No new secret, and no more than an ordinary login and `sudo` give. | Does not help when the accounts themselves are damaged. |
| Only the live medium | Always works, and nothing has to be built. | Needs a second computer or a medium at hand for a wrong line in a file. |

The third is built, as a [technical choice](#who-decided-what), and the text beside it names the fourth and the snapshots in the boot menu. [`rescue-login`](../../image/profile/airootfs/usr/lib/ferox/rescue-login) runs in place of systemd's shell, on the screen and on the serial line. It takes ordinary accounts that `sudo` allows everything, and always asks for the password, also when the settings of `sudo` ask for none. A normal start does not run it.

It does not protect against a person who holds the disk or can change the boot options: without encryption, both can read everything anyway. The initramfs, which runs before that, has no such login: when the root file system itself is not found, the live medium is the way.

## How it is checked

- `ferox-install --print-plan` prints this layout for one disk, with every size. An installation follows that plan or does not start.
- After the copy, the installer reads the disk again and compares each path with the image: type, content, owner, mode, link and capabilities. Only the two lists above may differ.
- [`vm_install_test.py`](../../tests/installer/vm_install_test.py) compares the written table, file systems, subvolumes and boot code with the plan, field by field. [`compare_installed.py`](../../tests/installer/compare_installed.py) reads the finished disk from outside and compares it with the image's own list of files, without the installer's code. It also fails when a line of the lists is not needed.

- [`vm_choices_test.py`](../../tests/installer/vm_choices_test.py) installs over Windows-like, LVM, MBR, RAID and Ferox disks and starts each on both firmwares, makes every choice once, and enters a system that does not start.

Only virtual machines were used. No physical disk was written.

## Who decided what

The owner [decided three points](https://github.com/Astraive/Ferox/issues/475#issuecomment-8150809469) on 28 December 2026, in [INS-001](https://github.com/Astraive/Ferox/issues/475):

> 1. The installer takes one whole disk.
> 2. Restoring a snapshot also rolls back passwords and service data. It warns about that first.
> 3. Files in `/home` stay.

The owner was not shown the rest. These are **technical choices made by Claude**, not words of the owner:

- **Layout.** At least 8 GiB, an EFI partition, GRUB for BIOS and UEFI, and Btrfs, as [listed](#the-written-places). An installation writes nothing else. The computer's boot list changes only when the person asks for it.
- **Going back.** Snapshots of a Btrfs subvolume are the way back. The replaced system is kept. The logs, other disks and the boot code stay. See [what a restore takes back](rollback-boundary.md).
- **Proof.** F2 is proved only in virtual machines with KVM: the two [F2 machines](target-contract/boot-and-recovery-evidence-matrix.md#f2-targets), with a target that is made for the run and a second disk that must not change. No disk of a real computer is written.
- **Later.** Encryption and dual boot on one disk are not in F2; F5 decides about them. Keyboard, language and time zone are in F2.
- **Rescue.** The password of the first user opens the rescue shell. Root has no password.

Neither list accepts a test result, a gate or a release. The follow-ups for encryption are [DEV-008](https://github.com/Astraive/Ferox/issues/425) and, for a disk shared with other systems, [INST-002](https://github.com/Astraive/Ferox/issues/486). The ticket names STO-008 for the larger storage scope of F5; it was never published.
