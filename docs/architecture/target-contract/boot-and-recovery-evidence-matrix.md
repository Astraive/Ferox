# Minimum boot and recovery evidence matrix

**Proposed review record for [FND-002 #6](https://github.com/Astraive/Ferox/issues/6).**
This is a test specification, not target approval or a compatibility statement.
No Ferox image was built, booted, installed or restored for this change. No
physical device was tested.

The [deployment vision](../../product/vision.md#8-deployment-reliability-and-compatibility)
requires a headless path. The [architecture](../ecosystem-architecture.md#architecture-invariants)
keeps a graphical desktop optional. The [F0 acceptance gate](../../project/management/delivery/acceptance-gates.md#what-qualifies-as-evidence)
accepts design records only; later gates need observed results. This matrix
uses the [OSB-009 candidate route](select-a-first-guest-architecture-using-available-evidence.md)
without adopting it as a support decision.

## Proposed first target

Propose an **x86_64 Linux host and x86_64 headless guest** with QEMU 10.0.13,
`pc-i440fx-10.0`, pinned SeaBIOS and TCG. Boot the **actual Ferox live ISO as
read-only optical media through firmware**, with serial on `ttyS0,115200n8`.
The checkpoint is a login followed by a successful nonce-bound shell command
on that serial console. A banner, firmware menu, kernel message, or direct
kernel launch does not meet the checkpoint.

Consider x86_64 UEFI separately: pin the machine option, OVMF code digest,
fresh variable-store template digest, Secure Boot state and serial mapping
before running that row. Treat KVM as another variant: record the host
capability, verify QEMU really initialized KVM, and record the actual firmware
and guest configuration. Neither TCG throughput nor a SeaBIOS result
establishes a KVM or UEFI result. A run that silently falls back to TCG fails
the KVM criterion, even if the guest reaches a shell.

Use an isolated non-graphical VM with networking disabled for the boot
checkpoint. For each run use only its read-only media and explicitly listed
scratch images. Never attach a host disk, live user home, persistent shared
write mount or physical passthrough device to a VM. Install and restore each
use a fresh disposable target; only that run's target can be written. Keep
before/after observations and the preservation record outside that writable
target. A physical test requires a separately approved lab target and
disposable medium. This plan grants no permission to run one.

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

## Matrix for reviewer acceptance

All proposed receipt aliases below are placeholders, not links to completed
evidence. Every row has **Not run** as its actual initial verdict. A row not
included in a future approved gate still needs an explicit scope disposition.

| Row and target configuration | Expected observation for Pass | Observed now and artifact SHA-256 | Owner and proposed receipt |
| --- | --- | --- | --- |
| `BOOT-BIOS-TCG`: x86_64 Linux to x86_64 QEMU PC, SeaBIOS + TCG, read-only ISO, serial only | The identified Ferox ISO boots through its firmware and optical path; observed serial login and run-bound test nonce response occur before the pinned stop. No GUI, network or persistent storage is needed. | **Not run**; Ferox ISO SHA-256 pending. | VM verifier · `BOOT-BIOS-TCG/serial` |
| `BOOT-UEFI-TCG`: same ISA, separately pinned QEMU machine and OVMF + TCG, fresh variable store | Actual UEFI optical loading and the same serial checkpoint are captured; firmware digest and Secure Boot state are explicit. | **Not run**; Ferox ISO and OVMF SHA-256 pending. | VM verifier · `BOOT-UEFI-TCG/serial` |
| `BOOT-KVM`: x86_64 Linux to x86_64 QEMU, KVM and one explicitly pinned firmware path | Logs confirm the selected KVM accelerator, firmware and optical media; the Ferox serial checkpoint is observed without fallback. Another firmware path needs another receipt. | **Not run**; Ferox ISO SHA-256 and an eligible KVM fixture pending. | VM verifier · `BOOT-KVM/serial` |
| `INSTALL-VM`: pinned VM and firmware tuple, read-only Ferox media and a fresh disposable install target | Record the write target and final layout, finish with zero writes outside the target, then detach the live ISO and reach a usable console from the installed system. A live console or installer exit alone cannot pass. | **Not run**; input ISO and installed artifact SHA-256 pending. | Installer verifier · `INSTALL-VM/layout-and-reboot` |
| `RESTORE-VM`: separately pinned VM tuple, disposable installed state, known recovery input and rollback point | Restore to the identified version/layout, restart from that disk, verify boot choice, system/version and ownership records, and link a passing `PRESERVE-USER-DATA` receipt for the same run. An installer pass or snapshot alone cannot pass restore. | **Not run**; original, rollback set and restored artifact SHA-256 pending. | Recovery verifier · `RESTORE-VM/restore-and-reboot` |
| `PRESERVE-USER-DATA`: independent verifier for the exact install or restore run, using read-only inspection of synthetic data | Seed known unrelated user files before the run. Compare exact paths, content SHA-256, and expected owner and permissions with the pre-run baseline; check the unrelated region was not overwritten. Record each discrepancy and the source of the baseline. Same author/recovery logs alone cannot attest preservation. | **Not run**; paired run and before/after manifest SHA-256 pending. | Independent data verifier · `PRESERVE-USER-DATA/before-after` |
| `PHYSICAL-BOOT`: one explicitly approved lab device (record actual model, ISA, firmware-mode, storage and console) | Capture that device booting the exact identified Ferox media through its own firmware to its declared console checkpoint. No VM result or different device substitutes for it. | **Not run**; approved device and Ferox media SHA-256 pending. | Hardware verifier · `PHYSICAL-BOOT/device-console` |
| `PHYSICAL-DEVICE`: capability-specific row for that exact lab device (record hardware revision, firmware and driver versions) | Run the named device check and observe its predeclared capability result. A physical boot alone does not demonstrate graphics, networking, storage, power management or any other device capability. | **Not run**; approved device check and Ferox artifact SHA-256 pending. | Hardware verifier · `PHYSICAL-DEVICE/capability` |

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

Before closing FND-002, an independent reviewer should record the exact
document revision, classify at least the serial login, unavailable physical
device and incomplete restore cases, and link the accepted matrix from
[issue #6](https://github.com/Astraive/Ferox/issues/6). Use the matrix itself
as the F0 design artifact, not a synthetic Pass or an F1 boot sign-off.
