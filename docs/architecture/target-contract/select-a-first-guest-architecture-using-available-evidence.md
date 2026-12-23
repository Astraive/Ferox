# First guest architecture: x86_64

**Recommendation, not approval.** Start with one headless x86_64 live ISO on an
x86_64 builder and an emulated x86_64 PC. This keeps the first build native
and matches a system emulator already available in the lab. A compiler target
alone cannot tell us whether the lab can boot that guest.

This [OSB-009 study](https://github.com/Astraive/Ferox/issues/18) informs the
[FND-002 matrix](https://github.com/Astraive/Ferox/issues/6). It uses Ferox
revision `0b519361cdca1cef174758baf97dced9978656fd`:
[deployment requirements](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/product/vision.md#8-deployment-reliability-and-compatibility)
and [headless operation](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/architecture/ecosystem-architecture.md#architecture-invariants).

## Proposed route

| Stage and owner | Input and method | Required handoff |
| --- | --- | --- |
| Build · image maintainer | Once the inputs are approved, provision a disposable x86_64 Arch Linux guest. Use the reviewed package snapshot and pinned Ferox image profile with [mkarchiso](https://man.archlinux.org/man/mkarchiso.1.en). | A Ferox x86_64 live ISO, source revision, profile and tool versions, input manifest and ISO SHA-256. No Ferox artifact exists in this study. |
| Boot · VM verifier | Check that digest. Attach the ISO read-only as optical media to a fresh [QEMU PC](https://www.qemu.org/docs/master/system/i386/pc.html), `pc-i440fx-10.0`, with SeaBIOS, TCG and `ttyS0,115200n8`. No writable host disk or persistent guest data. | Capture the firmware-to-console trace and an interactive shell response on the live medium. A banner, an extracted kernel launched directly or a reference distribution does not qualify. |

TCG avoids requiring hardware acceleration, at the cost of speed. Its timing
cannot establish KVM performance. BIOS is the candidate route, not a decision
to waive UEFI. Other firmware, physical devices, installation and recovery
need separate evidence. Neither building the ISO nor booting it is part of
this paper comparison.

## Reproduce the two decisions

The [fixture](examples/osb-009.json) separates the proposed route from two
runtime inventories. On 2026-12-16 UTC the lab host reported x86_64 Linux
and GCC 14.2.0 targeting `x86_64-linux-gnu`. QEMU 10.0.13 listed the machine
and TCG. To check the reference inventory, compare `uname -m`,
`gcc -dumpmachine`, and the outputs of `qemu-system-x86_64` with `--version`,
`-machine help` and `-accel help` separately. Check the SHA-256 of the
packaged SeaBIOS `bios-256k.bin` against the fixture. This inventory does
not establish that the proposed Arch builder is provisioned.

The second inventory is synthetic. Remove the matching system runtime while
keeping the compiler and all proposed settings unchanged. Run this paper
comparison from the checkout root with Python 3:

```python
import json
from pathlib import Path

study = json.loads(Path("docs/architecture/target-contract/examples/osb-009.json").read_text())
build, boot = study["build"], study["boot"]
for case in study["cases"]:
    same_target = (build["host"] == build["compilerTarget"].split("-")[0]
                   == build["target"] == boot["target"])
    can_run = boot["target"] in case["runtimeTargets"]
    decision = "propose" if same_target and can_run else "hold"
    print(case["id"], decision)
    assert decision == case["expected"]
```

| Case | Observation | Planning verdict |
| --- | --- | --- |
| Reference | Compiler target and available system runtime both match x86_64. | Propose the route for review; execution remains **Not run**. |
| Compiler only | The target compiler still matches. The environment has no runtime for that guest. | **Hold**. The VM verifier must identify a matching runner and repeat the comparison before recommending it. |

**Review status:** An independent review on 16 December 2026 found nothing that
blocks this study ([review](https://github.com/Astraive/Ferox/pull/149#issuecomment-7786528997)). The
[matrix](boot-and-recovery-evidence-matrix.md#f1-targets) has since named
other machines, with KVM, for F1. It also says whether the project owner has
accepted them. Until the build inputs and
target are approved, and the ISO and digest exist, a boot claim stays on hold.
A change of target, firmware, emulator or builder requires a fresh comparison.
