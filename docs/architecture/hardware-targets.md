# Test targets

**Status: Proposed**, except for the two F1 guests, which the owner [accepted](https://github.com/Astraive/Ferox/issues/8#issuecomment-8002379285) on 23 December 2026. [HWD-001](https://github.com/Astraive/Ferox/issues/464) asks the owner for the rest.

[targets.json](../project/evidence/targets.json) lists the machines on which Ferox may be tested, and what each has to show. It does not say that any of them is supported. [Image targets](image-targets.md) are something else: what an image may be planned for.

| Class | Rows today | What it asks before a test |
| --- | --- | --- |
| `virtual-machine` | F1 with BIOS and with UEFI: **admitted**. F2 with disks, Secure Boot on, encrypted root, a second system, all three together: proposed | Nothing more than the list for everybody |
| `workstation` | No device chosen | The workload, and which optional profile it needs |
| `laptop` | No device chosen | The battery's state |
| `headless` | No device chosen | Console, network, data volumes, operator |
| `portable` | A guest with a USB drive, and a real drive: both proposed | Transport, real size, whether kept data is encrypted, computers it may enter |
| `gpu-research` | No device chosen | Runtime, driver and device, and limits for heat and load |
| `cloud` | No provider chosen | Provider, account and payer, isolation, resources, access, removal |
| `dock` | No device chosen | Dock, port and cable |

`virtual-machine` is the scope of the first candidate. The other classes are where the [vision](../product/vision.md#8-deployment-reliability-and-compatibility) points. A direction admits nothing.

## Rules

1. **Only the owner admits a target.** An admitted row links to that decision and names an exact machine. Any other row is `proposed` or `excluded`, and a verdict for it is refused.
2. **No receipt means Not run.** The tool never turns a gap into a pass, and `supported` is always false: support is a decision of a release, and there is none.
3. **A receipt counts for one function of one machine.** It has to name the row's exact values. The name on the box is not enough, and neither is the next board revision, since makers change parts below one name.
4. **How it was seen matters.** A guest can't show a laptop's suspend, panel, radio or battery, the drivers of a real device, or whether speech output is usable. A local guest with a metadata disk is not a cloud.
5. **The base needs no tool that somebody chooses.** Compilers, virtual machines, a desktop and accelerator drivers are optional profiles. The table is refused when a class needs one of them. A console without a display says nothing about a desktop.
6. **Functions of one plug are apart.** Data, display, charging, network and unplugging of a dock each need a receipt. USB-C is a plug and promises none of them.

## Before a real computer or a cloud is used

The request answers every question under `consent.always` and those of its class: the owner's approval, whose it is, why its disks are disposable, the image's digest, the exact machine and drivers, every action, what may be written, what has to be seen, and how it gets back to its state from before. One missing answer blocks it. Four things are never allowed: a computer or a disk that somebody uses, a system without a licence, and costs that nobody agreed to.

A complete request is only ready to be put to the owner. Access has the times that the owner states; an open date stays open.

Unavailable equipment is **Not run** with the reason. It is no reason to test something else in its place.

## What may leave the lab

A record may hold the fields under `sharing.allowed`: classes, verdicts, versions and names that a maker publishes, and a drawing with made-up names. Serial numbers, network addresses, host names, places, lists of what somebody owns or installed, raw logs and pictures of a real session stay. One field that isn't allowed refuses the whole record. The check also looks for addresses, unique numbers and home directories in the allowed fields. It can't recognize every private word, so a person still reads the record.

## Running Ferox for others

`operatingModel` lists what nobody has decided: who answers when a system fails, how long a release gets fixes, who may restore and how fast, and what a report may hold. No gate so far authorizes staff, a promised uptime or a certificate.

## Proposed decision

The text that the owner is asked to accept in [HWD-001](https://github.com/Astraive/Ferox/issues/464), and with the laptop's list in [OSP-ADM-LAPTOP](https://github.com/Astraive/Ferox/issues/996):

> 1. For now Ferox is tested only in virtual machines on hosts with KVM: the two F1 guests, the two F2 guests with disks, and later guests with Secure Boot on, with an encrypted root (LUKS2), with a second system on the same disk, with a portable drive, and with all of these together. A later guest counts once its exact machine is in the table.
> 2. Every real computer, dock, accelerator and cloud stays **Not run**. Each one needs a decision of its own that names the exact machine or account. Computers and disks that somebody uses are never tested.
> 3. The table's lists are accepted: what each class has to show, a laptop's five functions among them, what a request has to say, and what may leave the lab.
> 4. The maintainer keeps the evidence until somebody else is named. A review of speech or braille output needs a person who uses it.
> 5. Nothing is called supported because of this.

It buys nothing, opens no account and permits no test on a real device.

## The tool

```sh
python3 scripts/check-targets.py                                   # check the table and list the rows
python3 scripts/check-targets.py verdict TARGET FUNCTION --receipt RECEIPT.json
python3 scripts/check-targets.py intake REQUEST.json               # may this be put to the owner?
python3 scripts/check-targets.py share RECORD.json                 # may this leave the lab?
```

It writes nothing. The [tools workflow](../../.github/workflows/image-tools.yml) runs it, and a [test](../../tests/verification/test_target_admission.py) compares the guests with the [evidence matrix](target-contract/boot-and-recovery-evidence-matrix.md). A receipt can't say `cloud` yet; the first test in a cloud adds that to the [receipt schema](../../tests/verification/receipt.schema.json).

A change of the table is a change of its evidence. Write the records again with `scripts/record-evidence.py` and review the difference.

Evidence: [HWD-001](../../tests/evidence/records/hwd-001.json), and for [scope](../../tests/evidence/records/osp-adm-claim.json), [cloud](../../tests/evidence/records/osp-adm-cloud.json), [running it for others](../../tests/evidence/records/osp-adm-enter.json), [accelerators](../../tests/evidence/records/osp-adm-gpu.json), [headless](../../tests/evidence/records/osp-adm-head.json), [laptops](../../tests/evidence/records/osp-adm-laptop.json), [revisions](../../tests/evidence/records/osp-adm-model.json), [removable drives](../../tests/evidence/records/osp-adm-port.json), [consent](../../tests/evidence/records/osp-adm-safe.json), [sharing](../../tests/evidence/records/osp-adm-transfer.json), [docks](../../tests/evidence/records/osp-adm-usbc.json) and [workstations](../../tests/evidence/records/osp-adm-ws.json).
