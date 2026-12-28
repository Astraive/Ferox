# The inventory of the disks

`ferox-plan disks` says which disks a computer has, what rests on them, and why some of them cannot be used. It only reads. It is the first part of `ferox-installer`, for the tickets OSI-001 to OSI-010 ([#629](https://github.com/Astraive/Ferox/issues/629) to [#638](https://github.com/Astraive/Ferox/issues/638)).

`ferox-install` does not use it yet, and keeps its own checks. The [layout of an installation](installed-system.md), one whole disk, is not changed by it. The choices on this page are technical ones of its pull request, not decisions of the project owner.

```text
/dev/sda          64.0 GiB       Example Disk
    cannot be used: a file system on it is mounted (mount 20)
/dev/sdb          64.0 GiB       Example Disk
```

## From the computer to an answer

1. **Records.** The program notes every device in `/sys/class/block`, then the mounts and the swap, and then every device again. A record has what the kernel says about size, flags, parent, holders and slaves, what udev found on the device, and both copies of the GPT. `ferox-plan records` prints them.
2. **One observation.** If anything differs between the two looks at the devices, the records are discarded. The answer then has only the differences, no disk can be selected, and the exit status is 1. On a computer the program looks up to three times. An observation without a difference has a generation: the digest of the devices, mounts and swap that were seen, and of the ID of this start.
3. **One graph.** Every device points at those it rests on. `--json` prints it. With `--records FILE` the answer is made from a file, so a reviewer can repeat it without the computer.

## What holds

| Question | Rule |
| --- | --- |
| What joins two devices? | Their numbers from the kernel, such as `8:16`. Never a name: `sdb1` is a partition of the device whose directory in `/sys` it is in. |
| What is unknown? | Unknown, with the reason. A size that cannot be read is not 0, and a disk that nobody can call writable is not writable. |
| What if something cannot be tied to a disk? | A partition without its disk, a mount without its device, or a line that cannot be read could be about any disk. So no disk can be selected. |
| Which reasons does a disk get? | Its own and those of its partitions, each with a code. "Read-only" is about the medium, "mounted", "swap" and "in use" are about now. |
| When is a disk in use? | See [below](#what-shows-that-a-disk-is-in-use). |
| When is a set complete? | Btrfs says how many devices it has, and the number has to be there. For RAID, LVM, ZFS and bcache it is unknown, so their members count as incomplete. So does the journal of an ext4 or XFS file system that is elsewhere. |
| What about a circle? | The kernel makes none. If the records have one, everything that is connected with it is indeterminate, and the rest is not touched by it. |
| What if the two copies of a GPT differ? | Both are in the answer, with the places where they differ. Neither is taken for the right one and nothing is repaired. It is no reason against the disk, because an installation replaces the whole table. |
| How is a mount of Btrfs found? | It has a number of its own, so its source in `/dev` has to be a name of a device. |

Without the privilege to read a disk, its table, the number of its Btrfs devices and whether something has it for itself are unknown. So no disk can be selected then.

## What shows that a disk is in use

No single list of the kernel has every use, so the program asks for several. One of them is enough to keep the disk from being used, and one that cannot be read is a reason too.

| Sign | What it shows | What it does not show |
| --- | --- | --- |
| Holders and slaves in `/sys` | Mapped devices, RAID, and anything else that the kernel links | Mounts, journals, loop devices |
| Mounts and swap in `/proc` | What this program sees mounted, with the place | Mounts that only other programs see, and the external journal of a file system |
| `loop/backing_file` of each loop device | A loop device that shows a disk or partition. The kernel links the two on neither side, and still lets others have the disk | Anything else |
| Opening the disk or partition for this program alone (`O_EXCL`, to read only) | Any mount wherever it was made, external journals, swap, mapped devices, RAID | Loop devices, and programs that only have the disk open |

The program opens each disk and partition alone for a moment, and gives it back. A mount that starts at that moment can fail with "busy".

If nothing is at the path that a loop device names, or the device there was not seen, it could be any disk, so none can be selected. If an ordinary file is there, its file system is found by its mount.

What cannot be seen:

- A program that has a disk open without asking for it alone, such as `dd`, or a virtual machine that has the disk as its own.
- A disk that this computer gives to others over a network in the same way.
- A loop device that another program made in a file tree of its own, if its path leads to another device here.
- Anything that starts after the look. A writer has to open the disk alone itself, and keep it open.

## To give away

`--shareable` prints the graph without serial numbers, IDs, aliases and mount points. In their place are tokens, and the same value has the same token everywhere, so it still shows which names belong to one disk. A token is the start of a SHA-256 over a random seed and the value. If two are equal, all of them get longer. If a serial number is still in the output, for example inside another name, there is no output.

`--seed TEXT` makes the same tokens again, to compare two exports. Whoever knows the seed can test guesses. The records and `--json` have the real values.

## How it is checked

- [The evidence of the ten tickets](../../tests/evidence/packages/install_inventory.py) runs the program on made-up records, one of them as it should be and one with the fault of the ticket. It compares each graph with one drawn by hand, and [the record](../../tests/evidence/packages/install-inventory.json) has both and their difference.
- [`read.rs`](../../crates/ferox-installer/tests/read.rs) reads made-up `sys` and `dev` directories, with disk images that `sfdisk` partitioned.
- [`disks_in_image.py`](../../crates/ferox-installer/tests/guest/disks_in_image.py) runs it in the live image on BIOS and UEFI, with disks on virtio, NVMe, SATA and USB, and compares it with `lsblk`, `findmnt` and `sfdisk`. A second run there uses disks in the ways that mounts and holders do not show: through a loop device, as the journal of another file system, and by a mount for one program only. It checks that they are free before and after that.

No physical computer was used. No RAID, LVM or ZFS was made in these tests; the live image only had a disk with the label of LVM.
