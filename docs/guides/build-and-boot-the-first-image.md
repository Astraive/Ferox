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
sudo ferox-install --disk /dev/sdX --install   # asks for a user and the choices, then for the disk path again
```

The installer works offline and writes only to that disk. It refuses a disk that is in use, cannot be read, is too small (under 8 GiB), is part of a storage set, or is the live medium itself.

It asks for these, and Enter takes the default. Each can be given as an option too:

| Choice | Default | What to know |
| --- | --- | --- |
| `--keymap` | `us` | It holds from the password question on, so that you type the password on the keyboard that you will have. `localectl list-keymaps` lists them. A serial line brings its own keyboard, and the boot menu always has a US one. |
| `--locale` | `C.UTF-8`, which is English | Ferox itself is not translated. `grep UTF-8 /usr/share/i18n/SUPPORTED` lists them. |
| `--time-zone` | `UTC` | `timedatectl list-timezones` lists them. |
| `--boot-entry`, `--no-boot-entry` | no | Only with UEFI. |

Without `--boot-entry` the computer's own list of boot entries stays as it is. If another system starts, choose the disk in the computer's boot menu. With it, the preview shows the list, and Ferox gets an entry that comes first. The others stay, and the last lines say how to take the new one away. If the computer refuses the entry, Ferox is installed all the same and starts by the boot menu.

An unused part of an old RAID, LVM, ZFS or bcache set is refused, because the other disks may still need it. If nothing does, `--erase-set-member` accepts the disk. Installing does not securely erase a disk: parts of the old data stay until something else is written over them.

The preview names the systems on the disk and the space in use, without writing: it says "encrypted" or "not recognised" where it cannot look inside. If the disk changes between the preview and your answer, nothing is written, and you start again with a new preview.

After the copy, the installer reads the disk again and compares it with the image. Only "Ferox is installed on" means success. When it stops earlier, or the power fails, the disk has no usable system. It then says so when the computer starts it, and you can run `ferox-install` on it again.

The installed system keeps a record of its image, layout and settings in `/var/lib/ferox/installation`, without passwords and serial numbers.

For a program, `--print-plan` prints what the preview is made of, as `name=value` lines. `--plan FILE` then installs only if that is still exactly the plan:

```sh
sudo ferox-install --disk /dev/sdX --user anna --print-plan >plan
sudo ferox-install --disk /dev/sdX --user anna --install --plan plan
```

[Where an installation writes](../architecture/installed-system.md) lists every place on the disk.

The disk gets a Btrfs system that starts on both BIOS and UEFI, also after it moved to another connection, such as from USB to SATA. A disk with sectors of 4096 bytes starts only with UEFI, and the installer refuses it on a computer that started with BIOS. Disk encryption and dual boot on one disk are not offered.

## Restore the system from a snapshot

The text for the bad day is [recovery.txt](../../image/profile/airootfs/usr/share/ferox/recovery.txt). It is on the live medium and on every installed system: `less /usr/share/ferox/recovery.txt`. This part says more about the same commands.

A snapshot keeps the state of the system at one moment. `ferox-install` ends by taking the first one, `installed`. Take another before a change that you may want to undo:

```sh
sudo ferox-restore --take before-update --reason "a new kernel"
sudo ferox-restore                                      # list them
sudo ferox-restore --snapshot before-update             # what a restore would do; changes nothing
sudo ferox-restore --snapshot before-update --restore   # asks for the name, then restores
```

Restart after a restore. Until then the computer goes on with the old system.

A restore takes back what the system snapshot contains: programs and their package records, the kernel, `/etc`, accounts and passwords, and service data in `/var/lib`. It does **not** touch `/home`, `/var/log`, the other snapshots or another disk. The boot code on the disk stays; GRUB's modules may stay to match it. Nested subvolumes are not in the snapshot. Their data stays in the replaced system. The preview names the packages, accounts and passwords that would change. [What a restore takes back](../architecture/rollback-boundary.md) has every part and some examples.

A snapshot is on the same disk as the system. It is not a backup.

### Undo it, or clean up

The replaced system is kept under a name such as `replaced-20261224-101500`, which the restore prints. To go back to it, restore that name in the same way. To copy a file out of it:

```sh
sudo mount -o ro,subvolid=5 UUID=$(findmnt -no UUID /) /mnt
sudo cp /mnt/@replaced-20261224-101500/etc/example.conf /root/
sudo umount /mnt
```

Nothing is deleted by itself. When you need a snapshot or a replaced system no more, delete it. This cannot be undone:

```sh
sudo ferox-restore --delete replaced-20261224-101500
```

With less than 0.5 GiB free, no snapshot is taken and nothing is restored, because a full disk would stop the running system.

### When the system does not start

**From the boot menu.** Press `s` in the menu, on the screen or over the serial line, and choose a snapshot. It starts with its own kernel. Changes to the snapshot's system files go into a temporary layer and disappear at restart. Changes to `/home` and `/var/log` stay after restart. The login says which command makes it the current system. If the menu itself is damaged, use the live medium.

**From the live medium.** Use the Ferox ISO from the installation. Recovery with other image versions has not been tested. The restore uses the installed disk's snapshot, not a copy of the live image.

Before a recovery review, record the approved disposable target and its identity (disk path, size, model and serial where available, root partition and file system UUID), the ISO digest and revision, and the recorded known-good snapshot and prior boot identity. Capture the unrelated data sentinel digest, metadata and location separately, before changing state. These records are prerequisites for the [approved install](https://github.com/Astraive/Ferox/issues/478), [known-good checkpoint](https://github.com/Astraive/Ferox/issues/480), and [recovery comparison](https://github.com/Astraive/Ferox/issues/482), not evidence that those checks have passed.

If several Ferox systems are found without a disk choice, it lists them and stops without restoring. Stop if the target is ambiguous, wrong, duplicated, or cannot be matched to the approved record. Do not guess from the disk path alone, even when only one installation is found. Use `--disk DISK` also to list and preview the intended disk. Replace the capitalized placeholders with the verified disk and snapshot names, not examples.

First list the snapshots on the explicitly selected disk:

```sh
sudo ferox-restore --disk DISK
```

Match the reported root partition and file system UUID to the approved record. Select the recorded known-good snapshot from the list; `installed` is only the initial snapshot, not necessarily the prior usable state. Stop if the snapshot is missing, incomplete, stale or otherwise not the intended prior state.

Preview that exact choice before any restore:

```sh
sudo ferox-restore --disk DISK --snapshot NAME
```

Read the preview and compare the identity and proposed changes to the approved recovery. Stop if the preview fails, the identity has changed, or the changes differ from what was approved. Only then, after explicit approval:

```sh
sudo ferox-restore --disk DISK --snapshot NAME --restore
```

When asked, type the exact snapshot name to confirm; if anything is wrong, cancel rather than proceeding. Do not proceed on a failed or incomplete restore.

After a successful restore, shut down and remove the ISO before restarting. Boot the verified installed target, as in [first installed boot without the ISO](https://github.com/Astraive/Ferox/issues/479). For the independent [rescue guide walkthrough](https://github.com/Astraive/Ferox/issues/438), retain the firmware and boot selection, a fresh answer from the prior usable console, and the known-good generation comparison (recorded system and boot identifiers on the same target, not simply a loader entry or usable shell). Independently compare the unrelated-data sentinel digest, metadata and location to the pre-restore record. The restore command alone, a boot menu, or an ordinary boot from the wrong generation is not a pass. Mark unavailable checks Blocked or Not run; these instructions do not demonstrate that the target booted or its unrelated data was preserved.

**From the emergency mode.** When the start stops early, for example because of a mistake in `/etc/fstab`, the screen and the serial line say so and ask for a user name. The name and the password of a person who may use `sudo` open a root shell. [Why it works like this](../architecture/installed-system.md#a-shell-when-the-system-does-not-start).

A power cut during a restore leaves either the old system or the restored one, never half of one. The next restore clears up what was left over. Ctrl-C or a closed terminal stops a restore only before the two systems change places. The last line says whether it was done, and the replaced system is kept in any case.

### When the boot code does not fit

GRUB's start code is outside the snapshots, and its modules in `/boot` have to be of the same version. A restore takes care of that. It stops only when the start code belongs neither to the snapshot nor to the current system, for example after another system wrote to the EFI partition. If the installed system still starts, install the start code again, with the disk in place of `/dev/sdX`, and then restore:

```sh
sudo grub-install --target=i386-pc /dev/sdX      # not on a disk with 4096-byte sectors
sudo grub-install --target=x86_64-efi --efi-directory=/efi --bootloader-id=ferox --no-nvram
sudo grub-install --target=x86_64-efi --efi-directory=/efi --removable --no-nvram
```

