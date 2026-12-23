# Negative media evidence and its clean control

**Paper study for [OSB-016 / Ferox #30](https://github.com/Astraive/Ferox/issues/30).**
No medium was created, modified, imported, or booted. All run and artifact
identities in the fixture are synthetic. This protocol addresses one live
optical boot row, not installation, restore, physical hardware, or adoption.

## Reviewed input and row

- [OSB-010 firmware eligibility study](separate-firmware-eligibility-from-firmware-availability.md),
  revision `bd30cf84f6db54f4b848485b4878e8c336ef3d4a`. It retains BIOS and
  ordinary UEFI as separate proposed requirements and keeps missing inputs
  **Not run**. The design criterion was completed in [Ferox #21](https://github.com/Astraive/Ferox/issues/21).
- [FND-002 boot evidence matrix](boot-and-recovery-evidence-matrix.md),
  revision `3ec59500bfb7ba55fa32f438eebaa727ab975e8a`. Its BIOS optical
  row supplies the candidate tuple and distinguishes boot evidence from
  installer, restore and preservation results.

Use the paper `BOOT-BIOS-TCG` row: x86_64 Linux host and x86_64 guest,
QEMU 10.0.13, `pc-i440fx-10.0`, TCG, pinned SeaBIOS, read-only optical
media, serial `ttyS0,115200n8`, offline, and a fresh isolated session
for each observation. The future VM verifier would record exact firmware,
machine and source/input-manifest and artifact SHA-256 pins, plus the
declared expected stage and stop rule before any run. This does not set a
timeout, authorize a run, or transfer BIOS evidence to UEFI or another row.

## Paired evidence protocol

1. **Pristine source, first run.** Record its artifact ID and SHA-256, keep
   the original unchanged, and use an independently identified session.
   The expected last stage is a same-session interactive challenge response.
2. **Changed disposable medium.** Record a different artifact ID and
   SHA-256, linked explicitly to the pristine source. Keep the same
   procedure, target and stop rule; only the medium is the changed input.
   In this paper example the expected and reported last stage is the
   firmware media check, without an interactive response. Record an
   unexpected last stage as a mismatch, not supporting evidence. This
   specifies no change mechanism or faulty image bytes.
3. **Pristine source, recovery check.** Recheck that the original artifact
   digest is unchanged and repeat on that same source in a fresh,
   independently identified session. Expect a new same-session interactive
   challenge response. This checks recovery of the original boot path,
   not restoration of installed state or data. A reused session or a
   different target is not a clean rerun.

Record the expected and reported last stage, distinct session/run and
artifact identities, source linkage, and result for each observation.
The VM verifier owns the record; an independent planning reviewer records
the exact revisions, a dated verdict for each case, and any dissent.
An independent reviewer approved this study on 17 December 2026
([review](https://github.com/Astraive/Ferox/pull/277#issuecomment-7810646959)). The project owner
still decides whether to adopt this protocol and target.

| Case | Only distinction from the reference | Planning verdict |
| --- | --- | --- |
| Complete paired reference | None; both artifact identities, the two predeclared stage outcomes, and a clean rerun on pristine media are present. | **Paper control matched**. The record would support a bounded comparison on that one tuple if these were verified observations. |
| Clean rerun omitted | Retain the first two observations and remove only the pristine rerun. | **Hold attribution**. Record the changed-medium failure as modeled, but do not attribute it to the changed input without the clean rerun. |

A clean rerun requires another isolated session, but without it a transient
fixture problem can masquerade as a media effect. Both cases remain
**Not run** for actual Ferox boot evidence. A recommendation or synthetic
classification is not sign-off.

## Reproduce the paper verdicts

Run this from the repository root: the [fixture](examples/osb-016.json)
is data only. Its digests and response bindings are placeholders, not
records of artifacts, sessions or interaction. The missing-rerun case
removes exactly that receipt. The extra controls reject reused sessions
or responses, a different target, an altered source digest and a mismatched
observed stage.

```python
import json
import subprocess
from pathlib import Path

path = Path("docs/architecture/target-contract/examples/osb-016.json")
study = json.loads(path.read_text(encoding="utf-8"))
assert study["synthetic"] and study["actualFeroxVerdict"] == "Not run"
for item in study["inputs"]:
    revision, source, blob = item["revision"], item["path"], item["gitBlob"]
    subprocess.run(["git", "merge-base", "--is-ancestor", revision, "HEAD"], check=True)
    for rev in (revision, "HEAD"):
        assert subprocess.check_output(
            ["git", "rev-parse", f"{rev}:{source}"], text=True
        ).strip() == blob

pristine = study["artifacts"]["pristine"]
disposable = study["artifacts"]["disposable"]
assert pristine["id"] != disposable["id"]
assert pristine["sha256"] != disposable["sha256"]
assert disposable["derivedFrom"] == pristine["id"]


def matches(receipt, artifact, stage, interactive):
    return (
        receipt is not None
        and receipt["target"] == study["rowId"]
        and receipt["artifactId"] == artifact["id"]
        and receipt["artifactSha256"] == artifact["sha256"]
        and receipt["expectedLastStage"] == receipt["reportedLastStage"] == stage
        and receipt["interactiveResponse"] == (receipt["runId"] if interactive else None)
    )


cases = {case["id"]: case for case in study["cases"]}
assert len(cases) == len(study["cases"])
assert cases["paired-control"]["replaces"] == {}
assert cases["clean-rerun-omitted"]["replaces"] == {"rerun": None}
for case in cases.values():
    first, changed, rerun = (
        (study["referenceReceipts"] | case["replaces"])[key]
        for key in ("first", "changed", "rerun")
    )
    ids = [receipt["runId"] for receipt in (first, changed, rerun) if receipt]
    matched = (
        len(ids) == len(set(ids)) == 3
        and matches(first, pristine, "interactive-response", True)
        and matches(changed, disposable, "firmware-media-check", False)
        and matches(rerun, pristine, "interactive-response", True)
    )
    verdict = "paper-control-matched" if matched else "hold-attribution"
    assert verdict == case["expectedPaperVerdict"], (case["id"], verdict)
    print(case["id"], verdict, study["actualFeroxVerdict"])
```
