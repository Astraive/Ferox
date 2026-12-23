# How the live root is found, and where the start stops

The initramfs of the live medium runs one hook of Ferox, [ferox-live](../../image/profile/airootfs/etc/initcpio/hooks/ferox-live). It finds the medium, checks the packed root on it and mounts it ([SYS-005](https://github.com/Astraive/Ferox/issues/247)). It takes the place of archiso's hook, which uses the first device with a fitting name, searches other devices when it finds none, and does not check the root unless asked.

What has to be in the initramfs for this is in [early boot](early-boot.md).

## Steps

| Stage | What happens | Reasons to stop |
| --- | --- | --- |
| `options` | Reads the command line. | `unsupported-option` |
| `medium` | Reads the start of every disk, disc and partition, and lists them. What the kernel makes itself, such as loop and device-mapper devices, is left out. Exactly one has to be an ISO 9660 volume with the identity from the boot entry. Names of the same disk count once. It then looks again before it opens the medium, and once more before it mounts the root. | `no-medium`, `ambiguous-medium`, `medium-lost`, `medium-replaced`, `unreadable-medium` |
| `payload` | Looks for the packed root at its one place on that medium. | `missing-payload` |
| `contents` | Reads the packed root to its end, and compares it with the SHA-512 digest beside it. | `incomplete-payload`, `wrong-payload`, `missing-record` |
| `format` | Accepts SquashFS only. | `unsupported-format` |
| `root` | Mounts it read-only and checks that it is. Changes go to a layer in memory. | `unmountable-root`, `writable-base`, `no-memory-layer` |
| `handover` | `/init` starts systemd, once. | `missing-init` |

The kernel numbers every device and every change of a medium. So another disc in the same drive is noticed, also when it has the same identity. A drive that cannot be read for a moment is asked again for five seconds.

Changes are limited to 256 MiB, or to `cow_spacesize=`. When the layer is full, writes fail with "No space left on device".

Options of archiso's own hook that Ferox does not have:

| Option | What happens |
| --- | --- |
| `verify=y` | The start stops with `unsupported-option`: there is no signature check. |
| `cow_device`, `cow_label`, `cow_persistent`, `cow_directory`, `cow_chunksize` | A line on the console says that the option has no effect. No change is ever kept on a disk. |
| `archisodevice`, `archisolabel` | The same. Only the identity `archisosearchuuid=` selects the medium. |
| `checksum` | The same. The packed root is always checked. |

From a drive that is not an optical one, a computer with 2 GiB of memory to spare copies the root to memory first, and the drive can be removed afterwards. `copytoram=y` or `n` decides it by hand. The copy is what is checked.

## When it stops

The console names the stage and the reason, for example:

```text
live-root: STOP at medium: ambiguous-medium: sda sr0 have the same identity. None is used. Leave one of them
```

Then there is a shell of the initramfs. No other medium or root is tried, and nothing was written to a disk. Correct the cause and type `exit`: everything is unmounted, and the search begins again from the start. `reboot -f` restarts the computer. The search waits up to 30 seconds for a slow drive, or as long as `rootdelay=` says.

If systemd itself ends, the kernel stops with "Attempted to kill init". It does not go back to the initramfs.

All lines are also in `/run/initramfs/live-root`, in the shell and in the running system. `break=medium` on the command line opens the shell after the medium was selected.

## Check it

```sh
python3 -B tests/boot/live_root_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware bios --accel kvm --out results/live-root-faults
```

The test starts the ISO's kernel and initramfs directly, once with an intact medium and then with one fault each: no medium, a clone, a drive that is unplugged, another disc, copies whose packed root is absent, cut, altered or of another format, and a wrong setting that is then corrected. A disk with a look-alike root is attached every time and must not change. The [observed receipts](../../tests/image/observed/live-root-faults-receipts.json) name the ISO and the workflow run.

## Limits

- A medium that a tool for several systems on one stick offers through device-mapper is not found. The start then stops with `no-medium`.
- The digest lies on the same medium. It shows damage and mix-ups. It does not show who made the medium.
- Every image of one package snapshot has the same identity ([OSB-220](https://github.com/Astraive/Ferox/issues/231)), so two media with different versions of Ferox can also be ambiguous.
- A clone that appears after the last look is not noticed.
- Seen in virtual machines only.
