# Ferox image profile

The [archiso](https://github.com/archlinux/archiso) profile of the first Ferox image: a live system with one terminal
that also works offline, for Intel machines. It is a prototype. [`scripts/build-iso.sh`](../../scripts/build-iso.sh)
builds it from the inputs pinned in [`inputs.json`](../inputs.json); running `mkarchiso` by hand skips those checks.

## Where it comes from

These files are adapted from the `baseline` and `releng` profiles of archiso v92 (commit
`8e3ead17e1e5cfde503534d23be918b8787d3dd3`), changed in December 2026. They stay under archiso's license,
[GPL-3.0-or-later](../../LICENSES/GPL-3.0-or-later.txt). The rest of this repository is under the [MIT license](../../LICENSE).

- `profiledef.sh`
- `efiboot/loader/loader.conf`
- `efiboot/loader/entries/01-ferox.conf`
- `packages.x86_64`
- `pacman.conf`
- `syslinux/syslinux.cfg`
- `airootfs/etc/mkinitcpio.conf.d/archiso.conf`
- `airootfs/etc/systemd/journald.conf.d/ferox-live.conf`
- `airootfs/etc/systemd/logind.conf.d/ferox-live.conf`
- `airootfs/etc/systemd/system/getty@.service.d/ferox-live-autologin.conf`
- `airootfs/etc/systemd/system/serial-getty@.service.d/ferox-live-autologin.conf`

## What differs from Arch's own medium

- No SSH server, cloud agent, guest agent or empty root password. Root is locked; the local consoles log in
  an ordinary user, `live`, who uses `sudo`. See the [live session record](../../docs/architecture/live-session.md).
- Nothing waits for a network, and no periodic connectivity check or background key refresh runs.
- `os-release` is owned by Arch's `filesystem` package. A pacman hook puts Ferox's copy back after every install or
  upgrade of that package, also on an installed system.
- The pacman keyring is made on each machine at its first start, because it holds a private key.
- `pacman.conf` here is for the build and names only the dated snapshot. The running system has Arch's stock
  `/etc/pacman.conf` and the normal mirrors in `/etc/pacman.d/mirrorlist`.

- The initramfs has the drivers from [`early-boot.json`](../early-boot.json) and no others. See
  [early boot](../../docs/architecture/early-boot.md).
- A hook of Ferox finds, checks and mounts the live root in place of archiso's. See
  [live root](../../docs/architecture/live-root.md).

## Live-only files

`airootfs/usr/share/ferox/live-only.txt` lists every file that must not reach an installed system, such as the automatic
login. The installer removes them from its copy. A new live-only file has to be added there; a test checks it.
It also removes the `live` user and its home.

Every account and every unit that starts needs a reason in [`live-session.json`](../live-session.json), and every file
made during the build one in [`root-files.json`](../root-files.json). The build compares the finished root with them.
A file here needs none: the build only checks that the root has the same copy, so review each one as it is added.

mkarchiso empties `/boot`. For the installer, the kernel remains at `/usr/lib/modules/<version>/vmlinuz` and the
microcode image at `/usr/share/ferox/live/boot/intel-ucode.img`.
