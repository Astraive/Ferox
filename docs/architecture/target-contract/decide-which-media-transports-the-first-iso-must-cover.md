# Media transport scope for the first ISO

Paper matrix for [OSB-014 #23](https://github.com/Astraive/Ferox/issues/23).
The recommendation is to require **two separately evidenced VM transports**
for the proposed first hybrid live ISO: read-only optical and a disposable
emulated removable block device. Keep optical first: it is already the
candidate first-boot route. The project owner still decides whether removable
coverage is included in the gate; no route, loader, or base is adopted here.
Both real execution rows are **Not run**.

## Inputs and proposed evidence rows

[OSB-009 #18](https://github.com/Astraive/Ferox/issues/18) is the completed
prerequisite. Its [reviewed register at the merge
revision](https://github.com/Astraive/Ferox/blob/6892556823ea4cd11fa3f941b72abeb086a007e9/docs/architecture/target-contract/select-a-first-guest-architecture-using-available-evidence.md)
proposes the x86_64 Arch builder, x86_64 QEMU PC, and BIOS/TCG optical path;
it does not admit a build or waive other targets. The [FND-002 matrix at its
merge revision](https://github.com/Astraive/Ferox/blob/3ec59500bfb7ba55fa32f438eebaa727ab975e8a/docs/architecture/target-contract/boot-and-recovery-evidence-matrix.md)
supplies the serial checkpoint and non-transferability rules. It is context,
not evidence that either transport passed.

The loader paths below are concrete layout references, not prescribed Ferox
bootloaders. [Archiso v92's releng profile](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/configs/releng/profiledef.sh)
selects Syslinux and systemd-boot; its [ISO layout
code](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/archiso/mkarchiso#L1468-L1535)
creates both an El Torito catalog and hybrid disk boot structures. The [UEFI
2.10 Errata A boot manager specification, §3.5.1.1](https://uefi.org/sites/default/files/resources/UEFI_Spec_2_10_A_July_16.pdf#page=169)
defines the x64 removable-media fallback path.

| Proposed required transport | Firmware entry and loader path to identify | Distinct observation and owner |
| --- | --- | --- |
| Read-only optical; first candidate | BIOS: El Torito catalog selects the ISOLINUX boot image (`boot/syslinux/isolinux.bin` in the reference). Ordinary UEFI, if included: its own El Torito EFI-platform entry selects the embedded EFI boot image; pin the selected EFI loader. | A VM verifier records the optical attachment, its read-only status, actual firmware/loader selection, and the serial checkpoint from this attachment. |
| Disposable removable-media emulation; recommend a separate row | BIOS: the virtual disk's hybrid MBR bootstrap takes the disk route into the ISO's Syslinux/ISOLINUX loader, not the firmware's optical catalog route. Ordinary UEFI, if included: the virtual disk's EFI system partition exposes `\EFI\BOOT\BOOTX64.EFI` to the firmware's removable-media boot manager. | A VM verifier records the disposable virtual block device and exact attachment model, the firmware choosing that device, the loader reached, and that attachment's serial checkpoint. An optical receipt is not a block-device receipt. No physical device or host disk is in scope. |

Both transports present **the same ISO bytes** and therefore the same live
kernel, initramfs and root filesystem payload, with the same source revision,
input manifest and ISO SHA-256. A case may reattach a bit-identical private
copy as an emulated device; a converted, rebuilt or altered ISO may not
stand in for that comparison. The case observes independent entry paths even
when the filesystem and loader files behind those entry points overlap.

For the controlled paper comparison use the OSB-009 proposed x86_64 guest
and x86_64 Linux host, QEMU 10.0.13, `pc-i440fx-10.0`, pinned SeaBIOS and
TCG, with `ttyS0,115200n8`. Boot evidence for a future actual row must
contain the firmware-to-loader trace and a nonce-bound interactive live
shell response on that console. Distinguish requested transport from
observed transport and bind the receipt to the exact artifact, loader and
guest tuple. For each future run pin the firmware digest, actual device
model, boot order, inputs and stop condition before running. Confirm
ordinary UEFI under its own pinned tuple if in scope; neither BIOS result
covers it. Keep Secure Boot, install, recovery, and physical-device testing
separate. Never attach a writable host disk, physical passthrough device or
persistent share; this paper study performs no disk operation.

## Review cases

1. **Reference:** The same synthetic ISO is identified in a matched optical
   receipt and a separately matched removable-device receipt. The paper
   comparison accepts each receipt for its own transport only. The shared
   artifact does not merge the two findings.
2. **Contrast:** Supply only the optical receipt, even when it is offered as
   a candidate for the removable row and both rows name the same digest.
   Optical stays supported by the synthetic receipt; the removable row
   stays **Not run / unresolved** because no matching removable execution
   was attempted. Rejecting the substitute is neither a removable-media
   failure nor a reviewed exclusion.

Optical reduces the first lab setup and isolates the existing firmware path;
emulated removable adds a distinct boot-entry/controller check without
granting physical-device access, but adds a row for each included firmware
configuration. Network boot, real USB, installed-system boot and recovery
are outside this study and cannot borrow either result.

**Independent planning reviewer:** pending; reproduce the matched and
optical-only classifications at the exact reviewed revision and record a
dated decision or hold. **Remaining decision owner:** Ferox project owner
for required transport coverage, firmware scope and any exclusion. A
recommendation and synthetic match are not gate sign-off or support claims.
