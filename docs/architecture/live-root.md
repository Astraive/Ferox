# How the live root is found, and where the start stops

The initramfs of the live medium runs one hook of Ferox, [ferox-live](../../image/profile/airootfs/etc/initcpio/hooks/ferox-live). It finds the medium, checks the packed root on it, mounts it and hands over to it ([SYS-004](https://github.com/Astraive/Ferox/issues/210), [SYS-005](https://github.com/Astraive/Ferox/issues/247)). It takes the place of archiso's hook, which uses the first device with a fitting name, searches other devices when it finds none, and does not check the root unless asked.

What has to be in the initramfs for this is in [early boot](early-boot.md).

## What the boot entry says

| Option | Meaning |
| --- | --- |
| `archisosearchuuid=` | The identity of the medium, for example `2026-12-15-00-00-00-00`. Needed. |
| `archisobasedir=` | The directory of the packed root on the medium. The root is `/ferox/x86_64/airootfs.sfs` there. Needed. |
| `ferox.image=` | The identity of the image that the packed root belongs to, 64 hexadecimal digits. Needed. |
| `rootdelay=` | How many seconds to wait for the medium, 30 if not given. |
| `copytoram=` | `y` or `n`: copy the packed root to memory first, or not. |
| `cow_spacesize=` | How much memory changes may take, 256 MiB if not given. |
| `break=medium` | Open a shell after the medium was selected. |

The hook makes one request of the first three, and prints it. The start stops before it looks at any device when one of them is absent, has two different values or is no identity or directory, and when `root=`, `archisodevice=` or `archisolabel=` names a root in another way. mkinitcpio's own `/init` would first wait for the device that `root=` names. The hook takes the name from it before that, so that the start stops at once.

A build knows the identity of its image before it packs the root: it is the digest of everything that goes into the build ([the medium](image-medium.md)). Both boot entries have it, and so does the record beside the packed root, `airootfs.sha512`, as a comment under the digest. The hook compares the two before it reads the root.

## Stages

| Stage | What happens | Reasons to stop |
| --- | --- | --- |
| `mounts` | Checks `/proc`, `/sys`, `/dev`, `/run` and the console before anything else, see [early mounts](early-mounts.md). | `missing-mount`, `conflicting-mount`, `earlier-state`, `missing-console` |
| `entry` | Counts the attempts of this start. | |
| `options` | Reads the boot entry. | `missing-selector`, `conflicting-selectors`, `invalid-selector`, `unsupported-option` |
| `medium` | Checks for sysfs at `/sys` and readable block-class and device-tree directories, not obscured by a non-sysfs mount at `/sys/class`, `/sys/class/block` or `/sys/devices`. Reads the start of every disk, disc and partition, and lists them. What the kernel makes itself, such as loop and device-mapper devices, is left out. Exactly one has to be an ISO 9660 volume with the identity from the boot entry. Names of the same disk count once. The order of the devices and their labels do not matter. It then checks the topology and looks again before it opens the medium, and once more before it mounts the root. A missing topology is distinct from a valid inventory with no matching medium. | `missing-topology`, `no-medium`, `ambiguous-medium`, `medium-lost`, `medium-replaced`, `unreadable-medium` |
| `payload` | Looks for the packed root at its one place on that medium, and compares the image that its record names with the boot entry. | `missing-payload`, `other-root` |
| `contents` | Reads the packed root to its end, and compares it with the SHA-512 digest beside it. That record has to name the image too. | `incomplete-payload`, `wrong-payload`, `missing-record` |
| `format` | Accepts SquashFS only. | `unsupported-format` |
| `root` | Mounts it read-only and checks that it is. Changes go to a layer in memory. | `unmountable-root`, `writable-base`, `no-memory-layer` |
| `init` | Finds the first program in the mounted root, and what it has to be started with. | `missing-init`, `incomplete-root` |
| `handover` | `/init` starts the first program, once. | |
| `started` | A service of the live root says that it runs, and from which root. | |

Each line on the console names the start and the attempt. The first part is the beginning of the kernel's boot ID:

```text
live-root 3a4c8b5f.1 handover: to /sbin/init of the root /dev/loop0
live-root 3a4c8b5f.1 started: systemd runs from the root /dev/loop0
```

Only both together show a successful start. `handover` alone says that the initramfs did its part, and the last line can be absent because the first program ended or because its [service](../../image/profile/airootfs/usr/lib/systemd/system/ferox-live-started.service) did not run.

A device whose first blocks say nothing is listed as `unresolved`, and one that cannot be read as `unreadable`. Neither is ever selected.

What the running system is made of:

```text
/  overlay "airootfs"
|- changes  /run/archiso/cowspace   tmpfs, writable, gone at power-off
`- base     /run/archiso/airootfs   squashfs, read-only
            `- /dev/loop0, read-only
               `- airootfs.sfs on the medium, or the copy in memory
                  `- /run/archiso/bootmnt   ISO 9660, read-only
```

The kernel numbers every device and every change of a medium. So another disc in the same drive is noticed, also when it has the same identity. A drive that cannot be read for a moment is asked again for five seconds.

When the layer for changes is full, writes fail with "No space left on device".

Options of archiso's own hook that Ferox does not have:

| Option | What happens |
| --- | --- |
| `verify=y` | The start stops with `unsupported-option`: there is no signature check. |
| `archisodevice`, `archisolabel` | The start stops with `conflicting-selectors`: only the identity selects the medium. |
| `cow_device`, `cow_label`, `cow_persistent`, `cow_directory`, `cow_chunksize` | A line on the console says that the option has no effect. No change is ever kept on a disk. |
| `checksum` | The same. The packed root is always checked. |

From a drive that is not an optical one, a computer with 2 GiB of memory to spare copies the root to memory first, and the drive can be removed afterwards. The copy is what is checked.

## When it stops

The console names the stage and the reason, for example:

```text
live-root 3a4c8b5f.1 STOP at medium: ambiguous-medium: sda sr0 have the same identity. None is used. Leave one of them
```

Then there is a shell of the initramfs. No other medium or root is tried, and nothing was written to a disk. Correct the cause and type `exit`: the search begins again from the start. Before the shell opens, everything is unmounted, and a line `cleanup:` says whether something is left. `reboot -f` restarts the computer. The options are in `/tmp/cmdline`, one on each line, and can be edited there.

If systemd itself ends, the kernel stops with "Attempted to kill init". It does not go back to the initramfs.

All lines are also in `/run/initramfs/live-root`, in the shell and in the running system.

## Check it

```sh
python3 -B tests/boot/live_root_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel kvm --out results/live-root-bios
```

The test starts the ISO's kernel and initramfs directly, once with an intact medium and then with one fault each, such as no medium, a clone, a late or unplugged drive, another disc, a damaged packed root, or a root without a program loader. A disk with a look-alike root is attached every time and must not change. The observed receipts for [BIOS](../../tests/image/observed/live-root-bios-receipts.json) and [UEFI](../../tests/image/observed/live-root-uefi-receipts.json) name the ISO and the workflow run.

## Limits

- A medium that a tool for several systems on one stick offers through device-mapper is not found. The start then stops with `no-medium`.
- The boot entry names the packed root by its place and by the image, not by its digest. The digest of the root is only known after the initramfs is made, and is read from the medium.
- The seconds of `rootdelay=` cannot cut short a drive that answers a read only after a long time.
- The digest and the name of the image lie on the same medium. They show damage and mix-ups. They do not show who made the medium.
- The identity of a medium has 8,640,000 values for each package snapshot. Two media with different images can rarely have the same one, and both attached are ambiguous. With the other one alone, the start stops at `payload`.
- A clone that appears after the last look is not noticed.
- Seen in virtual machines only.
