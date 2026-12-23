# From the kernel to the live root

The packed root lies on the boot medium. Whatever helps with finding and opening it has to be built into the kernel or lie in the initramfs; a copy inside the root comes too late. This page is about that part of the start: the [early boot policy](../../image/early-boot.json), and how a build is held to it ([SYS-002](https://github.com/Astraive/Ferox/issues/127), [SYS-003](https://github.com/Astraive/Ferox/issues/128)).

It covers the live medium. An installed system makes an initramfs of its own.

## The start, step by step

| Stage | What it needs | Where that is |
| --- | --- | --- |
| Kernel, first messages | zstd, PCI, ACPI, EFI, the 8250 serial port | Built in |
| Initramfs | zstd decoder, programs and scripts; then `/dev`, `/proc`, `/sys` and module loading | Built in |
| Boot medium | `ata_piix` on QEMU's `pc`, AHCI on `q35`; `sr_mod` and `cdrom` | AHCI built in, the others in the initramfs |
| Its file system | `isofs` | Initramfs |
| Changes | tmpfs | Built in |
| Live root | `loop`, `squashfs` with zstd, `overlay` | Initramfs |

The policy lists the stages in order, and the [kernel review](kernel-baseline.md) says which options and modules each one needs. If a need is absent, or only available from a later stage, the build stops and names both.

- **Transports.** Optical is the required one. A USB drive is a [proposed](target-contract/decide-which-media-transports-the-first-iso-must-cover.md) second one; its drivers are packed too, since people start the ISO that way. Each path goes from a device identifier to the driver that claims it.
- **Changes** go to memory only. If that cannot be set up, the start stops. A boot entry that names a disk for them is refused.
- **Consoles.** Both are built in, so they work from the kernel's first message. The boot entries keep the kernel's default level, which shows only warnings and errors; add `loglevel=7` to see everything. A console whose driver came from the root would hold the row, with the stages that nobody can see.

## Modules

The live hook [ferox-live](../../image/profile/airootfs/etc/initcpio/install/ferox-live) adds the drivers that the policy names and what they depend on. mkinitcpio's `block`, `filesystems` and `keyboard` hooks are not used: they packed about 970 modules and made the initramfs 26 MB larger. Keyboards, most USB controllers, AHCI, SATA and virtio disks are built into the kernel, and every other driver is loaded from the root later. Consequently the live medium does not start from an SD card slot, a FireWire drive, or a controller such as those of Hyper-V and VMware's PVSCSI.

Two kinds of USB device need more than the built-in drivers and `usb-storage`, which both leave them alone:

- **Controllers with a Renesas chip** (uPD720201, uPD720202) need `xhci-pci-renesas`. It asks for `renesas_usb_fw.mem` when the chip has no working ROM of its own, and no image package has that file. So ports on a card with a ROM work, and ports without one stay off. No such controller was tried.
- **Some card readers and disk bridges** need one of twelve `ums-*` drivers, which are packed. `ums-eneub6250` is not: that reader needs firmware that no image package has.

A build checks that

- exactly these modules are packed, each byte for byte the file of the reviewed kernel build, whatever the directory is called;
- every module they name is there, and the kernel can unpack them itself;
- the lookup files lead to every packed module and to nothing else.

`dm-snapshot` and two modules below it are packed only because archiso's own hook adds them. Nothing uses them.

## Firmware

**Baseline means what the first start needs.** That is one file, the Intel microcode, which the kernel reads from the front of the initramfs. One early driver, `xhci-pci-renesas`, asks for a file that no image package has. The policy names it with the reason why the driver is packed anyway; an absent file without such a reason stops the build.

The firmware of Wi-Fi, graphics, Bluetooth, sound and network adapters is optional. It stays in the root, where drivers find it once the system runs, and every package has its reason in the policy. An early driver that asks for firmware makes that file mandatory: calling it optional is then an error. No firmware package has a [redistribution review](redistribution-ledger.md) yet, and this list does not give one.

## Contents

Each entry of the initramfs needs an origin, which is an image package, the Ferox profile or a named tool, and a first user. A file without both stops the build, and so does a file or pattern of the policy that matches nothing. Everything belongs to root, and nobody else may write to it.

All programs and scripts find their interpreter and libraries inside the initramfs, and these can be executed. The policy also lists what the kernel, `/init` and the hooks start by name, such as `modprobe`; each name has to lead to such a program. `/init` can be started, and the directories it mounts on are directories of root.

The checks read the initramfs with a reader of their own, not with the program that packed it. An archive that ends too early is refused as a whole.

## The same bytes each time

mkinitcpio packs entries in a fixed order and without times, but two things still depended on the order in which a directory lists its files: the sequence of the microcode updates, and whether some empty links at the front stay. `ferox-live` fixes both. The image workflow makes the initramfs of the finished ISO twice more, with the files in other orders, and compares the bytes. This is about the initramfs alone, not the whole ISO.

## Check it

A build runs `plan` before it assembles anything and `image` before it hands out the ISO.

```sh
python3 -B scripts/check-early-boot.py plan --packages DIR    # the locked packages, by file name
python3 -B scripts/check-early-boot.py transition OLD NEW     # what another kernel package would change here
sudo python3 -B tests/boot/early_boot_test.py files --iso ISO --work DIR --out results/early-boot-files
python3 -B tests/boot/early_boot_test.py vm --iso ISO --work DIR --accel kvm --out results/early-boot-vm
```

`vm` lets QEMU load the kernel and the initramfs directly. It asks a fresh question in the early shell and compares the running files with the initramfs, starts once without the initramfs, and once with the ISO as a USB drive. Such a start skips the firmware, the boot loader and the ISO's boot entries, so it never replaces a [boot test](../guides/build-and-boot-the-first-image.md#test-it).

The [observed receipts](../../tests/image/observed/early-boot-receipts.json) name the ISO and the workflow run. The cases with made-up modules and archives are [evidence records](../project/management/delivery/evidence-records.md), one for each ticket.

## Limits

Seen only in QEMU with KVM. That a driver claims a device's identifier does not show that a real device works, and no physical computer was tried.
