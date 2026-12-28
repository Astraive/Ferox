# Firmware starts

This is how the two firmwares of the [test machines](target-contract/boot-and-recovery-evidence-matrix.md) reach the live system ([IMG-008](https://github.com/Astraive/Ferox/issues/62), [IMG-009](https://github.com/Astraive/Ferox/issues/63)). [firmware_boot_test.py](../../tests/boot/firmware_boot_test.py) follows it for every image.

| Step | BIOS | UEFI |
| --- | --- | --- |
| The firmware picks the medium | the boot catalog of the disc, or the first sector of the drive | an option that it makes for the drive itself; nothing is saved for Ferox |
| It loads | ISOLINUX | `\EFI\BOOT\BOOTX64.EFI`, which is systemd-boot |
| The loader shows | `Ferox Linux live (x86_64, BIOS)` | `Ferox Linux live (x86_64, UEFI)` |
| From there on | the kernel, the initial archive, the [live root](live-root.md) and the login, which are the same files for both | |

## What counts as a cold start

[cold_start.py](../../tests/boot/cold_start.py) decides it. A start counts when the console showed the firmware, the initramfs, the medium, the root and the login of this machine, and nothing gave the machine an earlier state. Two starts are independent when their console session, boot ID, machine ID and the shell's answers all differ.

The test saves the memory of a running guest and lets another machine go on with it. That shell answers as well as any, and it is refused: it has the boot ID of the first, and its console never showed a firmware.

With UEFI, each start gets a copy of the empty variable store, compared with the template before the start. A store that an earlier start has written to is refused, because it may hold a saved entry.

## What a result says, and what not

- A disc is no evidence for a USB drive, and BIOS is none for UEFI. A row without a receipt of its own stays **Not run**.
- The USB drive is emulated. Whether F1 needs this route is [the owner's choice](target-contract/decide-which-media-transports-the-first-iso-must-cover.md) and still open.
- The UEFI machine runs with Secure Boot off, and the image has no signature. Nobody may call its receipts a signed or verified chain. The test makes that claim once, and it is refused.
- No physical computer was started.

## Check it

```sh
python3 -B -m unittest tests/boot/test_cold_start.py
python3 -B tests/boot/firmware_boot_test.py --iso build/image/ferox-0.1.0-alpha.1-x86_64.iso --firmware uefi --accel kvm --out results/firmware-uefi
```

It needs the build receipt beside the ISO. The faults are made in a copy, which is deleted: a boot catalog without the BIOS entry, an EFI partition without the loader, and a boot entry without the initial archive.
