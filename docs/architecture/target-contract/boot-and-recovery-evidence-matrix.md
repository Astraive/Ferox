# Minimum boot and recovery evidence matrix

**Status: accepted for F1.** On 23 December 2026 the project owner accepted
x86_64 virtual machines, with BIOS and with UEFI, as the F1 targets
([record](https://github.com/Astraive/Ferox/issues/8#issuecomment-8002379285)).
The exact machines and what F1 leaves out are project choices, checked in the
review of [pull request 304](https://github.com/Astraive/Ferox/pull/304); they
were not put to the owner. Leaving out USB is still the owner's choice. The F2
and F5 rows are proposals.

This is the review record for
[FND-002 #6](https://github.com/Astraive/Ferox/issues/6). An independent
review of the first version found nothing that blocks it as a specification
([review](https://github.com/Astraive/Ferox/pull/181#pullrequestreview-6380979080)).
The F1 targets below are newer and have their review in the pull request that
adds them. Nothing here says that a computer is supported, and no physical
device was tested.

The [deployment vision](../../product/vision.md#8-deployment-reliability-and-compatibility)
requires a headless path. The [architecture](../ecosystem-architecture.md#architecture-invariants)
keeps a graphical desktop optional. The [F0 acceptance gate](../../project/management/delivery/acceptance-gates.md#what-qualifies-as-evidence)
accepts design records only; later gates need observed results.

## F1 targets

F1 needs a Pass in both rows of this table, for the same ISO: an **x86_64
guest on an x86_64 Linux host with KVM**, once with BIOS and once with UEFI.

| Row | Emulator and machine | Firmware image and SHA-256 |
| --- | --- | --- |
| `BOOT-KVM-BIOS` | `QEMU 8.2.2`, `machine pc-i440fx-8.2`, `accelerator kvm` | SeaBIOS, `bios-256k.bin sha256 1a9ea4f17bcfb27bda5728e2c21d9fa074cf7947b9b4910bb28213a735c96735` |
| `BOOT-KVM-UEFI` | `QEMU 8.2.2`, `machine pc-q35-8.2`, `accelerator kvm` | OVMF, `OVMF_CODE_4M.fd sha256 ad23261d43116abc3747d59a7837fbf578c9586a8993f4eeba064cd07eccb083`, `OVMF_VARS_4M.fd sha256 5d2ac383371b408398accee7ec27c8c09ea5b74a0de0ceea6513388b15be5d1e` |

Both rows share the rest: Secure Boot off, the ISO as read-only optical
media, 2048 MiB of memory, two processors of the host's own model, no network
card, no disk, and serial on `ttyS0,115200n8`. UEFI starts with a fresh copy
of the variable store. The guest starts through its firmware and the medium's
own boot loader, never with a kernel that QEMU loads itself.

These are the machines that the [image workflow](../../../.github/workflows/image-job.yml)
uses. Its log of
[23 December 2026](https://github.com/Astraive/Ferox/actions/runs/51316151714)
shows them on a hosted Ubuntu 24.04 runner, with the packages
`qemu-system-x86` 1:8.2.2+ds-0ubuntu1.20, `seabios` 1.16.3-2 and `ovmf`
2024.02-2ubuntu0.10. The runner installs the newest package of that Ubuntu
release, so these can change. `scripts/check-evidence.py` compares every
value in code marks in the table with the receipts of each image run, and a
[test](../../../tests/verification/test_matrix_targets.py) compares them with
the committed receipts. Another QEMU version, machine or firmware file stops
the check, and so does an image run without a compared receipt for each of the
two rows. Another machine is another target: review it, change this table, and repeat the
row. A new package revision of the same QEMU version does not stop it; the
boot receipt names the revision.

The checkpoint is a login followed by a successful nonce-bound shell command
on that serial console. A banner, firmware menu, kernel message, or direct
kernel launch does not meet the checkpoint. An attempt that falls back to
software emulation (TCG) fails the KVM criterion, even if the guest reaches a shell.

The [boot test](../../../tests/boot/boot_test.py) names its receipts
`BOOT-KVM/serial` for both rows; the firmware in the target tells them apart.
Its time limits are part of the test. The run above passed on both machines.
It is a **trial**: no target was accepted when it ran, so both rows still say
**Not run**. F1 repeats them with its own candidate after the acceptance.

### What F1 does not need

| Left out of F1 | Reason |
| --- | --- |
| Software emulation, `BOOT-BIOS-TCG` and `BOOT-UEFI-TCG` | It would start the same firmware and boot loaders again on a slower emulated processor. The tests can still use it where KVM is missing. |
| Secure Boot | Nothing in the first image is [signed for it](../image-targets.md). |
| The ISO as a USB drive | [OSB-014](decide-which-media-transports-the-first-iso-must-cover.md) recommends it as a second way in and leaves the choice to the owner. Tests of it stay welcome; F1 does not wait for them. |
| `INSTALL-VM`, `RESTORE-VM`, `PRESERVE-USER-DATA` | [F2](../../project/management/planning/milestones.md#f2--installation--recovery) decides about them. |
| `PHYSICAL-BOOT`, `PHYSICAL-DEVICE` | [F5](../../project/management/planning/milestones.md#f5--hardware--deployment) decides about them. |

A host package transaction has no row yet. F3 adds one before it tests one.

The studies OSB-009 to OSB-016 use QEMU 10.0.13, `pc-i440fx-10.0` and TCG for
comparisons on paper. They remain as written; this table names the F1 targets.

## F2 targets

**Proposed.** The owner has not approved these rows, so no run counts as a Pass
for F2 yet. They use the two [F1 machines](#f1-targets) with more memory and
with disks, which are image files on the host.

| Row | Machine | Disks |
| --- | --- | --- |
| `INSTALL-VM` and `RESTORE-VM`, BIOS | `QEMU 8.2.2`, `machine pc-i440fx-8.2`, `accelerator kvm`, `firmware bios`, `3072 MiB` | `blank 12 GiB raw virtio target`, `64 MiB random sentinel disk` |
| `INSTALL-VM` and `RESTORE-VM`, UEFI | `QEMU 8.2.2`, `machine pc-q35-8.2`, `accelerator kvm`, `firmware uefi`, `3072 MiB` | `blank 12 GiB raw virtio target`, `64 MiB random sentinel disk` |

The target has sectors of 512 bytes. A receipt fits a row when its target has
every value in code marks; `scripts/check-evidence.py` refuses an `INSTALL-VM`
or `RESTORE-VM` receipt that fits no row or two. `PRESERVE-USER-DATA` uses the
machine and the disks of the run that it judges.

F2 also needs one receipt for each of these, from the same ISO. They are cases
of the tests and not rows of their own:

| Case | BIOS | UEFI | Reason for an exclusion |
| --- | --- | --- | --- |
| NVMe, SATA and USB target, 12 GiB | Needed | Needed | |
| Target of exactly the smallest size, 8 GiB | Needed | Needed | |
| Target with sectors of 4096 bytes | Refusal only | Needed | A BIOS, and GRUB's code for it, count in 512 bytes. |
| A power cut and a signal in each step of an installation | Needed | Needed | |
| Unsafe, failing and vanishing disks | Needed | Needed | |
| A disk that held Windows, LVM, an MBR table, a RAID part or Ferox | Needed | Needed | |
| The first account: where its hash is, and which password holds after a restore | Needed | Needed | |
| Another keyboard, language and time zone | Needed | Needed | |
| The computer's list of boot entries | Refusal only | Needed | A BIOS has none. |
| A system that stops early, and the rescue login | Needed | Needed | |
| The steps of the recovery text | Needed | Needed | |

The receipts of one run are in
[tests/installer/observed](../../../tests/installer/observed). A
[test](../../../tests/verification/test_observed_receipts.py) checks that they
are about one image and one commit, name every ticket, and fit the rows. They
are a trial until the owner approves the rows.

A physical computer stays **Not run** in F2. It belongs to F5, and no virtual
machine stands in for it. Secure Boot is left out for the reason that F1 gives.

### Limits of every run

Use only the read-only media and explicitly listed scratch images of a run.
Never attach a host disk, live user home, persistent shared
write mount or physical passthrough device to a VM. Install and restore each
use a fresh disposable target; only that run's target can be written. Keep
before/after observations and the preservation record outside that writable
target. A physical test requires a separately approved lab target and
disposable medium; [test targets](../hardware-targets.md) lists what a request
for one has to say. This plan grants no permission to run one.

## Required record and verdict rules

Each row records the source commit, input-manifest and relevant artifact
SHA-256 values, target configuration (host/guest ISA, emulator or device,
machine, accelerator, firmware, serial endpoint, media, and write allowlist
as applicable), pinned procedure and stop condition, expected and observed
results, verdict, owner role, operator, date, independent reviewer and
sanitized receipt location. Pin any applicable boot timeout before starting
a run; never choose a timeout after observing failure. Use the proposed
receipt aliases below until actual immutable receipt URLs and digests exist.
Missing values are explicit, never copied from another target. For restore
rows record the original, rollback-set and restored-artifact identities.

Apply this key to **each** row:

| Verdict | When to record it |
| --- | --- |
| **Pass** | An exact approved target and artifact were exercised and all row-specific observations and mandatory receipts match. |
| **Fail** | An applicable run was attempted, but a pinned criterion failed, the stop condition was reached, or mandatory proof was missing when the attempt ended. State what is missing; failure of proof is not proof of data loss. |
| **Not run** | No applicable attempt was made, including when the artifact, firmware, accelerator, device or approval was unavailable. Record the blocker and what would enable a run. |
| **Not applicable** | A reviewer accepted a specific scope exclusion and reason for that row. Unavailable equipment alone is not an exclusion; a required row stays open. |

An approved target's result is only about that row and exact configuration.
Keep exploratory results from a reference distribution in a separate lab
record; they can demonstrate the lab path but not a Ferox Pass. An altered
artifact, accelerator, device, firmware or Secure Boot state is a different
tuple. Re-run affected rows rather than transferring the old verdict.

## Matrix

All proposed receipt aliases below are placeholders, not links to completed
evidence. Every row has **Not run** as its actual verdict. The last part of a
row's first cell says which gate needs it. A gate that leaves a row out still
records the accepted reason.

| Row and target configuration | Expected observation for Pass | Observed now and artifact SHA-256 | Owner and proposed receipt |
| --- | --- | --- | --- |
| `BOOT-BIOS-TCG`: x86_64 Linux to x86_64 QEMU PC, SeaBIOS + TCG, read-only ISO, serial only. **No gate.** | The identified Ferox ISO boots through its firmware and optical path; observed serial login and run-bound test nonce response occur before the pinned stop. No GUI, network or persistent storage is needed. | **Not run**; Ferox ISO SHA-256 pending. | VM verifier · `BOOT-BIOS-TCG/serial` |
| `BOOT-UEFI-TCG`: same ISA, separately pinned QEMU machine and OVMF + TCG, fresh variable store. **No gate.** | Actual UEFI optical loading and the same serial checkpoint are captured; firmware digest and Secure Boot state are explicit. | **Not run**; Ferox ISO and OVMF SHA-256 pending. | VM verifier · `BOOT-UEFI-TCG/serial` |
| `BOOT-KVM-BIOS`: the [machine above](#f1-targets) with SeaBIOS. **F1.** | Logs confirm KVM, the firmware and the optical media; the Ferox serial checkpoint is observed without fallback and before the pinned stop. No GUI, network or persistent storage is needed. | **Not run**; the F1 candidate's SHA-256 pending. | VM verifier · `BOOT-KVM/serial`, target `x86_64-qemu-bios-kvm-optical` |
| `BOOT-KVM-UEFI`: the [machine above](#f1-targets) with OVMF, a fresh variable store and Secure Boot off. **F1.** | The same as for BIOS, in a run and a receipt of its own. | **Not run**; the F1 candidate's SHA-256 pending. | VM verifier · `BOOT-KVM/serial`, target `x86_64-qemu-uefi-kvm-optical` |
| `INSTALL-VM`: the [F2 machines](#f2-targets), read-only Ferox media and a fresh disposable install target. **F2.** | Record the write target and final layout, finish with zero writes outside the target, then detach the live ISO and reach a usable console from the installed system. A live console or installer exit alone cannot pass. | **Not run**; input ISO and installed artifact SHA-256 pending. | Installer verifier · `INSTALL-VM/layout-and-reboot` |
| `RESTORE-VM`: the [F2 machines](#f2-targets), disposable installed state, known recovery input and rollback point. **F2.** | Restore to the identified version/layout, restart from that disk, verify boot choice, system/version and ownership records, and link a passing `PRESERVE-USER-DATA` receipt for the same run. An installer pass or snapshot alone cannot pass restore. | **Not run**; original, rollback set and restored artifact SHA-256 pending. | Recovery verifier · `RESTORE-VM/restore-and-reboot` |
| `PRESERVE-USER-DATA`: independent verifier for the exact install or restore run, using read-only inspection of synthetic data. **F2.** | Seed known unrelated user files before the run. Compare exact paths, content SHA-256, and expected owner and permissions with the pre-run baseline; check the unrelated region was not overwritten. Record each discrepancy and the source of the baseline. Same author/recovery logs alone cannot attest preservation. | **Not run**; paired run and before/after manifest SHA-256 pending. | Independent data verifier · `PRESERVE-USER-DATA/before-after` |
| `PHYSICAL-BOOT`: one explicitly approved lab device (record actual model, ISA, firmware-mode, storage and console). **F5.** | Capture that device booting the exact identified Ferox media through its own firmware to its declared console checkpoint. No VM result or different device substitutes for it. | **Not run**; approved device and Ferox media SHA-256 pending. | Hardware verifier · `PHYSICAL-BOOT/device-console` |
| `PHYSICAL-DEVICE`: capability-specific row for that exact lab device (record hardware revision, firmware and driver versions). **F5.** | Run the named device check and observe its predeclared capability result. A physical boot alone does not demonstrate graphics, networking, storage, power management or any other device capability. | **Not run**; approved device check and Ferox artifact SHA-256 pending. | Hardware verifier · `PHYSICAL-DEVICE/capability` |

`PRESERVE-USER-DATA` also accompanies any install that claims preservation; a
fresh blank-disk install cannot make that claim. The program that produces a
restore receipt and the person who checks the post-run data must not be the
same acceptance check.

## Paper review cases

Use the [synthetic inputs](examples/fnd-002.json). These are classification
exercises, not execution evidence. The fixture's boolean inputs express facts
assumed by each scenario; in a real run they require actual receipts.

| Case | Expected paper classification and reason |
| --- | --- |
| Identified Ferox optical boot with an interactive serial response | **Pass** under the assumed fixture facts, for that boot row only. No install, restore or hardware inference. |
| Arch reference medium with the same serial checkpoint | **Not run** for Ferox; the trace can be a separate lab receipt. |
| Verified Ferox medium, but only a banner before the attempt ends | **Fail**; no interactive checkpoint. |
| Physical device unavailable after a hypothetical VM Pass | **Not run** for the physical row; VM evidence is not transferable. |
| Device test excluded by an explicit reviewed scope reason | **Not applicable** for the stated scope only. |
| Completed restore attempt with correct reboot but no independent preservation receipt | **Fail** for restore (incomplete proof); **Not run** for the independent data check. Do not infer data loss or successful preservation. |
| Intended KVM run actually used TCG | **Fail** for the KVM row, even with an interactive shell. |

Issue #6 closed the design of this matrix, not the acceptance of a target.
The owner's acceptance of the F1 targets is recorded in
[FQA-F0 #8](https://github.com/Astraive/Ferox/issues/8#issuecomment-8002379285).
It is not an F1 boot sign-off.
