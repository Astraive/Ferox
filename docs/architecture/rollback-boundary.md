# What a system restore takes back

**Status: Proposed.** This is what the layout and [`ferox-restore`](../guides/build-and-boot-the-first-image.md#restore-the-system-from-a-snapshot) do today (ticket draft `INS-002`). The project owner has not accepted it. What is left to decide is [at the end](#for-the-owner-to-decide).

A restore puts a writable copy of a snapshot in the place of `@`. So the answer for each part follows from where it lies:

| Part | Answer | Which mismatch it can cause |
| --- | --- | --- |
| `/` (`@`): programs, `/etc`, `/root`, `/usr`, `/opt`, `/srv` | **Returns** | A change of settings after the snapshot is undone too. |
| `/boot` in `@`: kernel, initramfs, boot menu, GRUB's modules | **Returns** | None. GRUB's modules are the exception: they stay with the boot code when that is newer, see below. |
| `/var/lib/pacman` in `@`: the package records | **Returns** | None: files and records go back together. That is why `/var/lib` is not kept as a whole. |
| Other service data in `/var/lib`, such as a database | **Returns** | What was stored after the snapshot is gone from the restored system. The replaced system still has it. |
| `/etc/passwd` and `/etc/shadow`: accounts and passwords | **Return** | An older password is valid again. An account made after the snapshot is gone, but its files in `/home` stay, with a number instead of a name as their owner. |
| `/home` (`@home`) | **Stays** | A program that went back can meet settings in `/home` that a newer version wrote. |
| `/var/log` (`@log`), with [the records of Ferox's operations](rust-workspace.md#records) | **Stays** | None. |
| `/.snapshots` (`@snapshots`) | **Stays** | None. |
| A subvolume inside `@`, such as `/var/lib/machines` | **Not covered** | A snapshot leaves it out, and the restored system has an empty directory there. The data stays in the replaced system. |
| The EFI partition, `/efi` | **Stays** | A newer GRUB than the restored modules. See below. |
| The boot sector and the BIOS partition | **Stay** | The same, for BIOS. |
| Other disks, and the computer's list of boot entries | **Stay** | None from a restore. |
| The memory of running programs | **Not covered** | What a program writes to `/` between the restore and the restart goes to the replaced system. |

The replaced system is kept, so "returns" never destroys the newer state. It takes space until somebody deletes it. A snapshot is on the same disk and is not a backup.

## The boot code

GRUB's start code lies in the boot sector, in the BIOS partition and on the EFI partition, outside Btrfs. It has to be of the same version as GRUB's modules in `/boot/grub`. A restore compares both. When only the current system's modules belong to the start code, because GRUB was installed again after the snapshot, the restored system gets those modules. The start code itself is never written, so a full EFI partition or a power cut cannot damage it. When neither belongs to it, or the EFI partition is missing, the restore stops before any change.

The kernel, its initramfs, its modules and the boot menu all lie in `@` and return together.

## Three examples

**A bad package update.** A new version of a program does not start. A restore brings back the old files and pacman's old record of them, and the kernel that belongs to them. pacman agrees with what is on the disk. Files in `/home` that the new version changed stay changed.

**A changed password.** Somebody changes a password after the snapshot. The preview of a restore names the account, and after the restore the old password is valid. Whoever changed it because others knew it has to change it again.

**A database in `/var/lib`.** Rows that were added after the snapshot are missing. They are in the replaced system, in the same directory. Copy the directory from there, with the service stopped, or restore only when that loss is acceptable.

## Why not otherwise

`/var/lib` could be a subvolume of its own that stays. Then pacman's records would have to be moved elsewhere, since records that do not go back with the files are worse than lost rows: the next update would work from a wrong list. A subvolume for one service is possible today, made by the person who runs it, and is then "not covered".

## How it is checked

[`vm_restore_test.py`](../../tests/recovery/vm_restore_test.py) works through the three examples and the inner subvolume on an installed system, and restores across another kernel and another GRUB on both firmwares. [`preserve_check.py`](../../tests/recovery/preserve_check.py) shares no code with it and compares `/home`, the logs and a second disk from outside: content, owner, mode, time, links and attributes. Only virtual machines were used.

## For the owner to decide

1. May service data in `/var/lib` go back with the system, as long as the restore says so first?
2. May passwords go back, with the same condition?
3. May the boot code stay as it is, with its modules, instead of going back to the version of the snapshot?
