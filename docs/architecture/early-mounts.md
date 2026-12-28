# The first file systems and the console

Four file systems come from the kernel, not from the medium: `/proc`, `/sys`, `/dev` and `/run`. mkinitcpio's `/init` mounts them first. The hook [ferox-live](../../image/profile/airootfs/etc/initcpio/hooks/ferox-live) then checks them before any other hook runs, because udev and the search for the [live root](live-root.md) would otherwise fail later and for a reason that nobody sees.

| Place | Type | Who needs it first |
| --- | --- | --- |
| `/proc` | `proc` | `/init` reads the kernel's command line there |
| `/sys` | `sysfs` | udev and the search for the medium find the devices there |
| `/dev` | `devtmpfs` | the console and every drive |
| `/run` | `tmpfs` | udev and the hook keep there what they found |

`/init` itself is the first user of `/proc`. It reads the command line before a hook can run, so the check comes directly after that, and the repair below reads the line again.

## What is checked

| Reason to stop at `mounts` | Meaning |
| --- | --- |
| `missing-mount` | Nothing is mounted at the place. The line says who needs it. |
| `conflicting-mount` | Another type is mounted there, or more than one file system. It is left as it is. |
| `earlier-state` | `/run` holds something that this start did not write, for example the record of another start. |
| `missing-console` | A console that the kernel writes to, or `/dev/console`, has no device in `/dev`. |

When all is well there is one line, and it is the first of every start:

```text
live-root 3a4c8b5f.1 mounts: /proc proc, /sys sysfs, /dev devtmpfs, /run tmpfs, process 1 is init, the console is ttyS0
```

After a stop there is a shell. `exit` mounts what is missing, never over something, and checks again. Doing it twice changes nothing. A foreign mount has to be taken away by hand first. Without `/proc` the boot ID cannot be read, and the line begins with `00000000`.

## Across the switch to the root

The switch moves the four mounts to the new root, and the kernel keeps the number of each. The hook writes the numbers down as its last act but one, and the [first Ferox service](../../image/profile/airootfs/usr/lib/ferox/live-started) of the root compares them. A number alone would not do, since the kernel may give it to the next mount. So the service also looks whether each of the four is still listed before the root, which was mounted after them:

| Line | Meaning |
| --- | --- |
| `mounts: the same after the switch` | Nothing was lost. |
| `mounts: lost at the switch: systemd mounted /sys again, before any service` | The first program of the root was the first that needed it. The system goes on. |
| `STOP at started: lost-record: ...` | `/run` was lost, with everything that the initramfs had written. The service is the first that needs it. It fails, and the login still comes. |

## In the running system

[virtual-mounts.json](../../image/virtual-mounts.json) lists every file system that the kernel gives the running live system, with its type and what it is for ([SYS-009](https://github.com/Astraive/Ferox/issues/1032)). Nine are essential: the four above, terminals, shared memory, systemd's control groups, `/tmp`, and the memory that holds the session's changes. The others may be absent, because they depend on the firmware, the kernel's modules or what is running.

[virtual_mounts.py](../../image/ferox_image/virtual_mounts.py) compares a `/proc/self/mountinfo` with the list. A missing essential mount, one of another type, one that covers itself and one that nobody listed are findings, and the system is then not a usable baseline. Drives, the packed root and the layered root are storage: they are named beside the virtual mounts and not judged, so an unsupported drive is never reported as a missing mount.

[live_system_test.py](../../tests/boot/live_system_test.py) reads the list of a running guest, and takes one mount away in another.

## After a stop of the search

When the search for the medium stops, the hook gives back its mounts and loop devices, and then looks whether they are gone. Its answer is a line of its own, `cleanup: complete, ...` or `cleanup: incomplete, these are left: ...`, beside the reason for the stop.

## Check it

```sh
python3 -B -m unittest tests/image/test_live_root_hook.py
python3 -B tests/boot/early_mounts_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware uefi --accel kvm --out results/early-mounts-uefi
```

The guest test starts the ISO's kernel and initramfs directly. A fault comes from a second archive behind the initramfs, so the ISO stays as it is. The observed receipts for [BIOS](../../tests/boot/observed/early-mounts-bios-receipts.json) and [UEFI](../../tests/boot/observed/early-mounts-uefi-receipts.json) name the ISO and the workflow run.

## Limits

- Seen in virtual machines only, with a serial port.
- `/dev` missing altogether is tested without a guest: the console of a guest would then say nothing more.
- The check cannot see what `/init` did wrong before it, except by what is missing afterwards.
