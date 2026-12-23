# Build, boot and install the first Ferox image

This describes a **prototype**. It is not a release, a supported system or a passed milestone gate. The base and package snapshot are [accepted](../architecture/image-input-policy.md), but the F0 and F1 gates are still open, and no physical computer has been tested.

## What is in it

One x86_64 live ISO for BIOS and UEFI computers, aimed at Intel machines. It starts a text console on the screen and on the first serial port, with no desktop, profile, account, telemetry or remote login. NetworkManager runs, but nothing waits for a network. Scud and Glint are not included, as `ferox-status` says: packages are managed with pacman. Secure Boot must be off.

The live session logs in as the ordinary user `live`, on local consoles only, and `sudo` before a command runs it as the administrator. The [live session record](../architecture/live-session.md) says why, and what starts. An installed system has no automatic login and a locked root account.

## Build it

On an x86_64 Linux computer that can reach archive.archlinux.org. It needs gpg, python3 (3.11 or newer), tar and zstd; the script names what is missing.

```sh
sudo scripts/build-iso.sh --output build/image
```

The script takes exactly the files that [image/inputs.lock.json](../../image/inputs.lock.json) names: packages of the Arch snapshot of 2026-12-15, archiso 92-1 among them, and a signed Arch bootstrap system. It [acquires and checks](../architecture/image-input-admission.md) them all first, and then works without network. It stops if a digest or signature does not match and never uses a newer package or another mirror. With `--work DIR` the files stay in `DIR/cache`, and a later build with `--offline` needs no network at all. The output directory must not exist; it appears when everything is whole, with the ISO, its checksum, a list of every package with its digest, the package licenses, the contents of the image, and a build receipt. A build needs about 7 GB of free space, says so before it starts, and can [go on after a stop](../architecture/clean-builds.md).

Two builds of one commit on two separate hosted Linux computers gave identical bytes, and the workflow repeats that comparison. Another kind of processor, host system or file system was not tried. See [clean builds](../architecture/clean-builds.md#two-builds).

The snapshot is only for building. An installed system is set up to update from Arch's normal mirrors with `sudo pacman -Syu`. No test covers an update yet, because the test machines have no network, so take a [snapshot](#another-snapshot) first.

The clock is not set from the network by default. If it is wrong, downloads fail; turn it on with `sudo timedatectl set-ntp true`.

## Test it

The [image workflow](../../.github/workflows/build-image.yml) builds the ISO on a GitHub runner, then starts it in virtual machines with KVM and no network. To repeat a test locally with software emulation:

```sh
python3 tests/boot/boot_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware uefi --accel tcg --out results/boot-uefi
python3 tests/boot/live_session_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware uefi --accel tcg --out results/session-uefi
python3 tests/installer/vm_install_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel tcg --out results/install-bios
```

The boot test passes only when a shell on the serial console answers a fresh question, as the [shell checkpoint](../architecture/target-contract/define-the-minimum-proof-of-an-interactive-shell.md) requires. The live session test checks who logs in, how administration works and which services start, also when one of them fails. `live_state_test.py` and `live_terminal_test.py`, in the same directory, check [what a session leaves behind](../architecture/live-state.md) and [its terminal](../architecture/live-terminal.md). The install test also checks that a second disk is unchanged, starts the installed system without the ISO, and restores a snapshot. Each test writes a receipt. A run without KVM is never reported as a KVM result.

## Get or share the ISO

Images appear on the [releases page](https://github.com/Astraive/Ferox/releases) once a person has published them. Check a download against `SHA256SUMS` from the same release with `sha256sum --check --ignore-missing SHA256SUMS`.

Many of the packages are under licenses, such as the GPL, that ask whoever shares the image to share the source code too. A link to Arch Linux is not enough. So each release has the source code of every package beside the ISO, and a list of the packages with their licenses. Whoever passes the ISO on has to pass these on as well.

The [draft release workflow](../../.github/workflows/draft-release.yml) makes such a release from `main`. It builds and tests the image, collects the source code with [collect_sources.py](../../image/collect_sources.py), and attaches everything to a draft. It never publishes: a person reads the draft first.

## Install it

> **Warning:** installing erases the whole disk you choose.

Start the live ISO, then:

```sh
sudo ferox-install                             # list the disks
sudo ferox-install --disk /dev/sdX             # preview; writes nothing
sudo ferox-install --disk /dev/sdX --install   # asks for a user, then for the disk path again
```

The installer works offline and writes only to that disk. It refuses a disk that is in use, cannot be read, is too small (under 8 GiB), is part of a storage set, or is the live medium itself. It does not change the computer's boot order: if another system starts, choose the disk in the computer's own boot menu.

The preview names the systems on the disk and the space in use, without writing: it says "encrypted" or "not recognised" where it cannot look inside. If the disk changes between the preview and your answer, nothing is written, and you start again with a new preview.

After the copy, the installer reads the disk again and compares it with the image. Only "Ferox is installed on" means success. When it stops earlier, or the power fails, the disk has no usable system. It then says so when the computer starts it, and you can run `ferox-install` on it again.

The installed system keeps a record of its image, layout and settings in `/var/lib/ferox/installation`, without passwords and serial numbers.

For a program, `--print-plan` prints what the preview is made of, as `name=value` lines. `--plan FILE` then installs only if that is still exactly the plan:

```sh
sudo ferox-install --disk /dev/sdX --user anna --print-plan >plan
sudo ferox-install --disk /dev/sdX --user anna --install --plan plan
```

[Where an installation writes](../architecture/installed-system.md) lists every place on the disk.

The disk gets a Btrfs system that starts on both BIOS and UEFI, also after it moved to another connection, such as from USB to SATA. A disk with sectors of 4096 bytes starts only with UEFI, and the installer refuses it on a computer that started with BIOS. Disk encryption, dual boot on one disk, and other languages, keyboards or time zones are not offered yet. The defaults are UTF-8 English, a US keyboard and UTC.

## Restore the system from a snapshot

`ferox-install` ends by taking one read-only snapshot of the finished system,
`/.snapshots/installed`. Restoring it puts `/` back as it was right after
installation, including `/etc`, installed packages, the package database, and the
kernel in `/boot`.

It does **not** touch:

- `/home` and `/var/log`, which are separate subvolumes and keep their current content;
- the EFI system partition and the GRUB start code on the disk, which are outside Btrfs.

A snapshot is on the same disk as the system. It is not a backup.

### From the installed system

Log in, become root with `sudo -i`, then:

```sh
mount -o subvolid=5 UUID=$(findmnt -no UUID /) /mnt
mv /mnt/@ /mnt/@broken
btrfs subvolume snapshot /mnt/@snapshots/installed /mnt/@
umount /mnt
reboot
```

The first command shows the whole Btrfs filesystem, where the running system is the
subvolume `@`. The next two set it aside and put a writable copy of the snapshot in its
place. Anything written to `/` between these commands and the restart goes to `@broken`.

### From the Ferox live medium, when the system does not start

Become root with `sudo -i`. Find the Btrfs partition of the installed disk with `lsblk -f`
(label `ferox`). With `/dev/sdX3` standing for that partition:

```sh
mount -o subvolid=5 /dev/sdX3 /mnt
mv /mnt/@ /mnt/@broken
btrfs subvolume snapshot /mnt/@snapshots/installed /mnt/@
umount /mnt
reboot
```

Remove the medium before the computer starts again.

### Check, then clean up

After the restart, look at the restored system. The old one is still there, so files can be
copied out of it:

```sh
sudo mount -o subvolid=5 UUID=$(findmnt -no UUID /) /mnt
ls /mnt/@broken
```

To go back to it instead, repeat the steps with the two names swapped: move `@` to another
name and move `@broken` to `@`.

When nothing in it is needed any more, delete it. This cannot be undone:

```sh
sudo btrfs subvolume list /mnt        # subvolumes inside @broken, if any, come first
sudo btrfs subvolume delete /mnt/@broken
sudo umount /mnt
```

If the delete reports "Directory not empty", first delete the subvolumes listed below
`@broken/`, such as `@broken/var/lib/machines`, in the same way.

### Another snapshot

Take one before a change you may want to undo, for example before a system update:

```sh
sudo btrfs subvolume snapshot -r / /.snapshots/before-update
```

Then restore with `@snapshots/before-update` in place of `@snapshots/installed`.

If GRUB itself was updated and installed again after the snapshot, run `grub-install` again
after a restore, because its start code on the disk and its files in `/boot` should match.
