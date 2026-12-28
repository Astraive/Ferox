# Installation and recovery: which evidence belongs to which ticket

The installer and the restore were built from ticket drafts before the tickets of F2 were published. The published tickets use some of the same IDs for **other** questions. This page says which run answers which published ticket ([F2REC-001](https://github.com/Astraive/Ferox/issues/441)). It accepts nothing: F2 is decided in [FQA-F2](https://github.com/Astraive/Ferox/issues/442).

> **Never cite these receipts by ID alone.** `INS-005/same-plan` is about the draft `INS-005`, a plan that programs can read. The published INS-005 ([#479](https://github.com/Astraive/Ferox/issues/479)) is about the first start without the medium. Write "draft" or the issue's number.

## Where the evidence is

| | |
| --- | --- |
| Receipts | [tests/installer/observed](../../../tests/installer/observed): 208 receipts, all Pass, of one image on the two proposed [F2 machines](../../architecture/target-contract/boot-and-recovery-evidence-matrix.md#f2-targets) |
| Image | SHA-256 `13a0e229a555b3f79e9bd2f43ea1098a37bd4e437ec4525f1dd69f43b1fc94d9`, seen on 24 December 2026 in [run 51526495740](https://github.com/Astraive/Ferox/actions/runs/51526495740) |
| Commit | `a60e01b11a2e0d2bd129382b5ee4f406791342cc` in the receipts. The history was rewritten on 27 December to correct authors, with the same files: it is now `d910dbca7a6cba21a5ef2015fec85a781429f547` |
| Merged | Pull requests [306](https://github.com/Astraive/Ferox/pull/306) (`db2a83d`), [307](https://github.com/Astraive/Ferox/pull/307) (`ad3a76d`) and [309](https://github.com/Astraive/Ferox/pull/309) (`4587645`) |
| Since then | [899](https://github.com/Astraive/Ferox/pull/899) and [900](https://github.com/Astraive/Ferox/pull/900) changed the preview's lines and the language names, and [906](https://github.com/Astraive/Ferox/pull/906) the guide and the recovery text. The [image workflow](../../../.github/workflows/build-image.yml) repeats all of these tests for each such change, but its new receipts are not committed. |

The runs are a trial: the F2 machines are a proposal, and the owner's decision on #475 is not about them. No physical computer was used; that stays **Not run**.

## The published tickets

| Ticket | What answers it | State |
| --- | --- | --- |
| INS-001 [#475](https://github.com/Astraive/Ferox/issues/475), storage and recovery boundary | [Where an installation writes](../../architecture/installed-system.md), with two alternatives, and [what a restore takes back](../../architecture/rollback-boundary.md). `INSTALL-VM` compares the disk with the plan, `INS-002/examples` the restore with the document. An ambiguous target is refused in `INS-009/unsafe-disks`, an unusable snapshot in `REC-009/refusals`. | **Decided by the owner**, in [this comment](https://github.com/Astraive/Ferox/issues/475#issuecomment-8150809469): one whole disk; a restore also rolls back passwords and service data, after a warning; files in `/home` stay. Every other point is a [technical choice made by Claude](../../architecture/installed-system.md#who-decided-what). |
| INS-002 [#476](https://github.com/Astraive/Ferox/issues/476), read-only list of targets | Nothing changes: `INS-007/contents`, `INS-007/installed-ferox`, `INS-009/untouched`. Mounted, foreign and failing disks are refused with a reason: `INS-009/unsafe-disks`. The path alone is not the identity: `INS-009/disk-taken-away`. | Met on the trial machines |
| INS-003 [#477](https://github.com/Astraive/Ferox/issues/477), preview, stale and cancelled plans | Same state, same plan: `INS-005/same-plan`, `INS-007/contents`. Lost line: `INS-008/lost-serial-line`. Every way to cancel, another plan and a changed disk: `test_every_way_to_cancel_at_every_question`, `test_only_the_plan_of_this_moment_is_carried_out` and `test_a_disk_that_changed_since_the_preview_is_not_erased` in [test_ferox_install.py](../../../tests/installer/test_ferox_install.py), on loop devices. | Met on the trial machines. The same disk could give a plan with its partitions in another order: `test_the_plan_of_an_installed_system_is_the_same_each_time` failed on 27 December in [run 52086622965](https://github.com/Astraive/Ferox/actions/runs/52086622965). Pull request [907](https://github.com/Astraive/Ferox/pull/907), merged with [1311](https://github.com/Astraive/Ferox/pull/1311) (`cd920c8`), puts the partitions in a fixed order; [test_plan_order.py](../../../tests/installer/test_plan_order.py) checks it. The receipts are older; in them the order was the same both times. |
| INS-004 [#478](https://github.com/Astraive/Ferox/issues/478), apply the approved plan | `INSTALL-VM`, with a second disk that stays the same. Nothing incomplete is called installed: `INS-013/cut-*`, `INS-014/*`, `INS-015/damaged-copy`. Over earlier systems: `INS-012/*`. | Met on the trial machines |
| INS-005 [#479](https://github.com/Astraive/Ferox/issues/479), first start without the medium | `INSTALL-VM` starts the disk with no medium and no network card, and names the image, the disk, the firmware and the console. The files, package records and enabled services equal the image's, but for [listed differences](../../../image/profile/airootfs/usr/share/ferox/installed-differences.txt). [vm_install_test.py](../../../tests/installer/vm_install_test.py) also asks the installed system for a desktop or a profile; that is newer than the receipts. | Met on the trial machines |
| INS-006 [#480](https://github.com/Astraive/Ferox/issues/480), checkpoint and boot choice | `REC-003/start-a-snapshot`, `REC-003/deleted-snapshot`, `REC-008/little-space`. `REC-009/refusals` refuses eight cases before a change, and `REC-009/without-the-fault` restores after them. Damaged: a snapshot with a file that can't be read, and one without its kernel. Stale: one whose boot code on the disk belongs neither to it nor to the current system (`boot-code-of-neither`), and one that can be written, so it may have changed after it was taken (`writable-snapshot`). | Met on the trial machines |
| INS-007 [#481](https://github.com/Astraive/Ferox/issues/481), interrupted operations | Installation: a cut and two signals in each of eight steps, a second try after each, and `INS-013/after-signals`. Restore: `REC-002/cut-*`, `REC-009/signals-at-the-exchange`. The second disk never changed. | Both criteria met. **Open:** its first requirement, a stored operation with its plan and stage. An unfinished disk says only that it is unfinished. That is the journal of [OSI-141](https://github.com/Astraive/Ferox/issues/769) to [OSI-150](https://github.com/Astraive/Ferox/issues/778). |
| INS-008 [#482](https://github.com/Astraive/Ferox/issues/482), earlier state back, other data unchanged | `RESTORE-VM`, `REC-001/restore`, `REC-004/*`, `REC-005/*`, `REC-007/*`, and on the same disk `PRESERVE-USER-DATA` and `REC-006/separate-check` by a program that shares no code with the restore. `REC-002/manual-steps` shows that the test sees a disk that doesn't start. | Met on the trial machines |
| INS-009 [#483](https://github.com/Astraive/Ferox/issues/483), the operator's procedure | [Guide](../../guides/build-and-boot-the-first-image.md#restore-the-system-from-a-snapshot) and [recovery text](../../../image/profile/airootfs/usr/share/ferox/recovery.txt); `DOCX-002/commands` runs every command of the text. The receipt is about the text of 24 December. Pull request [906](https://github.com/Astraive/Ferox/pull/906) (`c896b8f`) added what to record first, when to stop, and the comparison afterwards. | **Open:** a reader who did not build it. |
| DESK-010 [#417](https://github.com/Astraive/Ferox/issues/417), headless entry and return | In only with the first user's password, on screen and serial line, and on with the start: `REC-011/ordinary-start`, `REC-011/broken-fstab`. Into a snapshot and back out, with nothing kept: `REC-003/start-a-snapshot`. Cancelled restore: `REC-001/preview-and-cancel`. | Met on the trial machines |
| DOCX-002 [#438](https://github.com/Astraive/Ferox/issues/438), walk through the guide | `DOCX-002/commands` is a program and no reader. 906 gave the guide its prerequisites and stop conditions; nobody has walked through it since. | **Not run**: it needs an operator who did not write the guide. |
| F2REC-001 [#441](https://github.com/Astraive/Ferox/issues/441), this page | The two tables, and a [test](../../../tests/verification/test_f2_ledger.py) that compares them with the receipts. | Met |

`INSTALL-VM`, `RESTORE-VM` and `PRESERVE-USER-DATA` are rows of the evidence matrix. Each result was seen with BIOS and with UEFI, except the four of draft `INS-019`.

## Drafts and published tickets

A draft that is **answered** has receipts or a merged document. None of them is a reason to build something again.

| Draft | Its question | Answered by | Published ticket |
| --- | --- | --- | --- |
| `INS-001` | Disk layout and written places | [Document](../../architecture/installed-system.md), `5ad4e82`; partly the [owner's decision](../../architecture/installed-system.md#who-decided-what) | #475 |
| `INS-002` | What a restore takes back | `INS-002/examples`; partly the [owner's decision](../../architecture/rollback-boundary.md#who-decided-what) | #475 |
| `INS-003` | Machines and rows of F2 | [Matrix](../../architecture/target-contract/boot-and-recovery-evidence-matrix.md#f2-targets), `306d7d8`; proposed | #475, #442 |
| `INS-004` | Encryption, dual boot, language | [Document](../../architecture/installed-system.md#encryption-dual-boot-language-and-profiles); technical choice | #475; later #425 |
| `INS-005` | A plan that programs can read | `INS-005/same-plan`; for the order of its partitions see #477 | #477 |
| `INS-006` | Stop when the disk changed since the preview | [Unit tests](../../../tests/installer/test_ferox_install.py) on loop devices; no receipt | #477 |
| `INS-007` | A preview changes nothing | `INS-007/contents`, `INS-007/installed-ferox` | #476, #477 |
| `INS-008` | Every way to cancel | `INS-008/lost-serial-line`, and the unit tests | #477 |
| `INS-009` | Unsafe target disks | `INS-009/unsafe-disks`, `INS-009/untouched`, `INS-009/disk-taken-away` | #476 |
| `INS-010` | Which systems and data would be lost | `INS-010/contents` | #476, #477 |
| `INS-011` | Install and start on both firmwares | `INSTALL-VM` | #478, #479 |
| `INS-012` | Replace an earlier system | `INS-012/windows`, `INS-012/linux-lvm`, `INS-012/old-mbr`, `INS-012/stale-raid`, `INS-012/ferox` | #478 |
| `INS-013` | Interrupted installation | `INS-013/cut-*`, `INS-013/ctrl-c-*`, `INS-013/sigterm-*`, `INS-013/again-*`, `INS-013/after-signals`, `INS-013/finished-is-recognised` | #481 |
| `INS-014` | Write errors and a full target | `INS-014/*` | #478 |
| `INS-015` | Compare the copy with the image | `INS-015/damaged-copy` | #478 |
| `INS-016` | The first account | `INS-016/where-the-hash-is`, `INS-016/an-older-password` | #475 |
| `INS-017` | Keyboard, language, time zone | `INS-017/german`, `INS-017/unknown-names` | #475; screen texts in #413, #414 |
| `INS-018` | Kinds of virtual disks | `INS-018/nvme`, `INS-018/sata`, `INS-018/usb`, `INS-018/sectors-of-4096`, `INS-018/smallest`, `INS-018/too-small` | #478 |
| `INS-019` | The computer's boot list | `INS-019/bios`, `INS-019/with-the-choice`, `INS-019/without-the-choice`, `INS-019/refused-by-the-firmware` | #487, #488 in part |
| `INS-020` | A record on the installed system | `INSTALL-VM`, six of its checks | #479 |
| `INS-021` | Serial line, keyboard, screen reader | `INS-021/transcript`; no person with a screen reader took part | #411 in part |
| `REC-001` | Restore with a preview | `REC-001/preview-and-cancel`, `REC-001/restore` | #482 |
| `REC-002` | Power cut during a restore | `REC-002/cut-*`, `REC-002/manual-steps` | #481 |
| `REC-003` | Start a snapshot from the menu | `REC-003/start-a-snapshot`, `REC-003/deleted-snapshot` | #480, #417 |
| `REC-004` | Restore from the live medium | `REC-004/*` | #482 |
| `REC-005` | Boot code, kernel and modules agree | `REC-005/updates`, `REC-005/full-efi-partition` | #482 |
| `REC-006` | A separate check of other data | `REC-006/separate-check`, `PRESERVE-USER-DATA` | #482 |
| `REC-007` | Packages and files agree | `REC-007/packages`, `REC-007/files-without-records` | #482 |
| `REC-008` | Take and delete snapshots | `REC-008/little-space`; a deletion in `REC-010/undo` | #480 |
| `REC-009` | Refuse what can't be completed | `REC-009/refusals`, `REC-009/without-the-fault`, `REC-009/signals-at-the-exchange` | #480, #481 |
| `REC-010` | Undo a restore | `REC-010/undo` | #482 |
| `REC-011` | Rescue shell | `REC-011/ordinary-start`, `REC-011/broken-fstab` | #417 |
| `VER-006` | Receipts row by row | `VER-006/same-result`, `4ec8c35` | #441 |
| `VER-007` | Cuts and faults at chosen moments | Used by `INS-013` and `INS-014`; [self-test](../../../tests/boot/test_serial_vm.py), no receipt | #481 |
| `DOCX-002` | Text equals what the tests do | `DOCX-002/commands` | #483, #438 |

`VER-002` to `VER-005` were published with the meaning of their drafts (#36, #133, #134, #135) and are closed. The IDs `RINS-*`, `STO-*` and `VER-006` upwards that the published tickets name have no ticket.
