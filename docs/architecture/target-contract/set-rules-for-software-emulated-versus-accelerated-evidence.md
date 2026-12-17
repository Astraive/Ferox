# Classifying TCG and KVM evidence

This paper rubric for [OSB-012](https://github.com/Astraive/Ferox/issues/31)
uses the reviewed [OSB-009 guest study](select-a-first-guest-architecture-using-available-evidence.md)
and the [FND-002 boot and recovery matrix](boot-and-recovery-evidence-matrix.md).
It neither approves a target nor changes the matrix. No Ferox image, VM boot,
KVM run, or performance measurement was exercised for this study.

## Classify what was actually observed

Record the requested accelerator and the accelerator QEMU actually initialized.
An advertised capability, a configured `-accel` value, or the presence of an
interactive shell by itself is not proof of the actual accelerator. Preserve
an attributable runner record for the actual mode; if none is available, mark
the mode unverified. Keep firmware, machine, console and media identities pinned
as required by the matrix. Do not infer a physical-device result from either
virtual mode.

| Actual mode and observation | Functional evidence | Comparative timing |
| --- | --- | --- |
| TCG, with the run-bound serial checkpoint | Supports the exact software-emulated row if its other required evidence matches. | Does not establish KVM timings. |
| KVM, with the same checkpoint | Supports the exact accelerated row if its other required evidence matches. | Does not establish TCG timings. |
| Mode missing or unverified, but checkpoint observed | Retain the serial observation, but it cannot satisfy an accelerator-specific row. | Reject the receipt for comparative performance. |
| KVM requested, TCG observed | Fail the attempted KVM row. Keep the TCG trace separate; do not credit it automatically to another row. | Do not count the trace as a KVM sample. |
| Known mode, checkpoint absent | No functional checkpoint; apply the matrix's verdict for the attempted row. | Do not treat it as a successful boot sample. |

A known accelerator is necessary, not sufficient, for comparison. A separately
approved measurement needs the same artifact digest, host and guest shape,
machine, firmware, resources, media, checkpoint, timing method, and relevant
host conditions for both modes. Record repetitions and variability rather than
comparing single elapsed times from different jobs. The pinned boot timeout is
an acceptance limit, not a throughput result. A functional Pass must not be
promoted into a performance or cross-mode compatibility claim.

## Reproduce the paper verdicts

The [synthetic fixture](examples/osb-012.json) uses the OSB-009 target values at
Ferox `3ec59500bfb7ba55fa32f438eebaa727ab975e8a`. The first two synthetic receipts
share a tuple and observed checkpoint and differ only in the modeled actual
execution mode. Neither has a run digest, threshold, or timing result to reuse.
The contrasting case omits the actual mode. From the repository root, run:

```python
import json
from pathlib import Path

root = Path("docs/architecture/target-contract/examples")
study = json.loads((root / "osb-012.json").read_text(encoding="utf-8"))
guest_study = json.loads((root / "osb-009.json").read_text(encoding="utf-8"))
assert study["synthetic"] is True
assert study["sharedBootTuple"] == {
    key: guest_study["boot"][key] for key in study["sharedBootTuple"]
}
assert guest_study["boot"]["accelerator"] == "tcg"
assert study["performanceMeasurements"] is None
assert study["cases"][0]["receipt"].keys() == study["cases"][1]["receipt"].keys()
assert {
    key for key, value in study["cases"][0]["receipt"].items()
    if study["cases"][1]["receipt"][key] != value
} == {"actualAccelerator"}

for case in study["cases"]:
    receipt = case["receipt"]
    mode = receipt.get("actualAccelerator")
    required_mode = receipt.get("requiredAccelerator")
    if mode not in {"tcg", "kvm"}:
        result = ("unclassified-mode", "reject-mode-unverified")
    elif required_mode and required_mode != mode:
        result = ("fail-requested-row", "reject-mode-mismatch")
    elif not receipt["serialCheckpoint"]:
        result = ("checkpoint-not-observed", "reject-no-checkpoint")
    else:
        result = (f"checkpoint-in-{mode}", "requires-controlled-measurement")
    assert list(result) == case["expected"], case["id"]
    print(case["id"], *result)
```

The printed classifications are paper verdicts, not runtime observations. An
independent reviewer should record the exact revision, both reference verdicts,
the contrasting verdict, and a dated review decision. Real boot and performance
checks remain **Not run**. Revisit the comparison when the pinned target or
procedure changes.
