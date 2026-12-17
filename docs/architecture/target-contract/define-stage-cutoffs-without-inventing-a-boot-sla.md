# Checkpoint and timeout policy for the first serial boot row

Paper study for [OSB-013](https://github.com/Astraive/Ferox/issues/28).
This is a proposed observation policy, not approval to run a VM or a promise
of how quickly Ferox boots. No Ferox image was built or booted for this study.

## Review inputs and evidence row

| Pin | What it contributes |
| --- | --- |
| [OSB-010](https://github.com/Astraive/Ferox/issues/21) at `bd30cf84f6db54f4b848485b4878e8c336ef3d4a` | Keep the required BIOS optical and ordinary UEFI optical rows distinct; an unavailable fixture does not waive its row. |
| [OSB-011](https://github.com/Astraive/Ferox/issues/22) at `36c5fec8bd5937682065e81827759c0e7b21289b` | Capture an RX shell prompt, TX run-bound challenge, and distinct exact RX response in that order on the same console and session before the stop. |
| [FND-002](https://github.com/Astraive/Ferox/issues/6) at `3ec59500bfb7ba55fa32f438eebaa727ab975e8a` | Pin the target, stop and artifact before any run; keep the actual evidence verdict separate from this exercise. |

Proposed row: `BOOT-BIOS-TCG`; x86_64 Linux host and x86_64 headless guest,
QEMU 10.0.13, `pc-i440fx-10.0`, TCG, SeaBIOS
(`fc6d2ea888862e6b26d53fb877ab712324726eb8f44eb6baf076c64a31f1c3fb`),
read-only virtual optical drive, `ttyS0,115200n8`; owner **VM verifier**.
An actual run needs the exact source revision, input-manifest and ISO
SHA-256, emulator and firmware verification, declared console ID, unique run
and session IDs, operator, observation budgets and stop procedure. The paper
cases use a single fictitious ISO identity and no real artifact digest.
Ordinary UEFI, acceleration, installation, recovery and physical hardware
need their own rows and receipts.

## Observation and stopping rules

1. Start one monotonic timer at VM launch. Pin a total observation budget
   and a maximum wait for each next checkpoint before launch. Measure the
   stage wait from launch or the last newly verified checkpoint. The next
   cutoff is the earlier of the total deadline and that stage deadline; reaching
   either stops observation before another event can qualify. Neither
   repeated output nor a newly reached stage moves the total deadline.
2. Capture the ordered checkpoints: firmware enters the declared optical
   route, first affirmative live-userspace observation, login prompt, shell
   prompt after login, transmitted challenge, and exact response. The first
   checkpoints explain progress; only the full prompt/challenge/response
   proves interactivity. Use one declared console and session throughout.
   Out-of-order, duplicate, echoed, stale or cross-session lines do not count
   as progress. Record an early capture loss or operator stop explicitly;
   don't infer later events or reset either clock in the same receipt.
3. At completion or stop, retain the last verified checkpoint and its
   timestamp, total elapsed time, next missing observation if any, applicable
   deadline and rationale, plus a sanitized trace binding observations to
   identity and direction. Freeze the trace when observation stops, then
   follow the pinned guest stop procedure and retain the receipt separately.
   A rerun uses fresh identifiers and a nonce.
4. A trace stopped without the interactive response is **Inconclusive** for
   the paper observation, never a boot pass. For an approved real run whose
   required evidence was not obtained, FND-002 still classifies its row as
   **Fail** with the missing proof and stop reason. An unattempted row, including
   the real Ferox row here, remains **Not run**. Even a complete synthetic
   checkpoint says nothing about an actual boot.

## Reproduce the paper observations

The [synthetic inputs](examples/osb-013.json) share the target, one mock
artifact label, and the same budgets: 180 seconds total; 45, 55, 40, 40,
35, and 30 seconds for the successive checkpoints. The numbers were chosen
to illustrate the rules, not calibrated to a reference image. Each case
starts a separate hypothetical session at zero. All events refer to the
row's declared serial console. Each entry gives the monotonic second,
session ID, direction and exact observed text.

| Case | Last checkpoint (elapsed from launch) | Observation end and rationale | Paper verdict |
| --- | --- | --- | --- |
| Slow but advancing | Exact challenge response at 171 s | Stop at 171 s: every new checkpoint fell strictly inside its stage deadline; the response arrived before the 180 s total cutoff. | Checkpoint complete |
| Cutoff before the challenge | Shell prompt at 151 s | Stop at 180 s: the total cutoff is earlier than the 186 s stage cutoff for sending the challenge; neither TX nor the exact response was captured. | Inconclusive |
| Stall with repeated output | Live-userspace checkpoint at 85 s | Stop at 125 s: duplicate output did not extend the 40 s wait for login; an event at the cutoff does not count. | Inconclusive |
| Other-session and late response | Challenge TX at 157 s | Stop at 180 s: the command echo and another session's response do not count; the correct session's response at the cutoff is too late. | Inconclusive |
| Capture ended early | Live-userspace checkpoint at 85 s | Capture ended at 112 s, before the 125 s stage cutoff, with no login prompt. | Inconclusive |

Replay from the repository root; the Git pins bind the two prerequisite
documents and the parent without claiming any verified VM inputs.

```python
from pathlib import Path
from subprocess import check_output
import json

root = Path("docs/architecture/target-contract")
fixture = json.loads((root / "examples/osb-013.json").read_text(encoding="utf-8"))
assert fixture["synthetic"] is True and fixture["bootAttempted"] is False
for revision, file, blob in fixture["inputPins"].values():
    refs = (f"{revision}:{root / file}", f"HEAD:{root / file}")
    for ref in refs:
        assert check_output(["git", "rev-parse", ref], text=True).strip() == blob, ref
target = fixture["target"]
assert target["rowId"] == "BOOT-BIOS-TCG" and target["artifactSha256"] is None
baseline = json.loads((root / "examples/osb-009.json").read_text(encoding="utf-8"))["boot"]
assert all(target[key] == value for key, value in baseline.items())
total, budgets, cases = fixture["totalSeconds"], fixture["stageSeconds"], fixture["cases"]
assert total > 0 and len(budgets) == 6 and min(budgets) > 0
for key in ("id", "session", "nonce"):
    assert len({case[key] for case in cases}) == len(cases)

for case in cases:
    nonce = case["nonce"]
    command = rf'''printf 'FEROX-%s:%s\n' '{nonce}' "$((6 * 7))"'''
    stages = [
        ("optical-route", "rx", "optical-route-entered"),
        ("live-userspace", "rx", "live-userspace-entered"),
        ("login-prompt", "rx", "login:"),
        ("shell-prompt", "rx", "operator$ "),
        ("challenge-sent", "tx", command),
        ("challenge-response", "rx", f"FEROX-{nonce}:42"),
    ]
    end = case["captureEndSeconds"]
    times = [event[0] for event in case["events"]]
    assert times == sorted(times) and all(0 <= t <= end for t in times)
    i, checkpoint, observed = 0, "launch", 0
    deadline = min(total, budgets[i])
    for now, session, direction, content in case["events"]:
        if now >= deadline:
            break
        if session != case["session"] or (direction, content) != stages[i][1:]:
            continue
        checkpoint, observed = stages[i][0], now
        i += 1
        if i == len(stages):
            break
        deadline = min(total, observed + budgets[i])
    if i == len(stages):
        verdict, reason, elapsed = "checkpoint-complete", "response-observed", observed
    else:
        verdict, elapsed = "inconclusive", min(end, deadline)
        reason = ("capture-ended" if end < deadline else
                  "total-cutoff" if deadline == total else "stage-cutoff")
    got = dict(verdict=verdict, reason=reason, elapsedSeconds=elapsed,
               lastCheckpoint=checkpoint, lastCheckpointSeconds=observed,
               applicableDeadlineSeconds=deadline)
    assert got == case["expected"], (case["id"], got)
    print(case["id"], verdict, reason, elapsed, checkpoint, observed, deadline)
```

Compare both required cases from the same fixture revision and record
separate reviewer verdicts and the date. The controls check that a same-time
boundary, repeated output, interrupted capture and off-session evidence
cannot be promoted to success. Every actual evidence row remains **Not run**.

## Ownership and trade-offs

A per-stage limit makes a stuck checkpoint actionable; a separate total cap
prevents progress or log noise from making the observation open-ended.
A shorter wait can cut off a slow guest that would later respond; a longer
one ties up the lab. Neither shows performance compliance. The VM verifier
proposes a budget with rationale for the exact target and supplies evidence.
The independent planning reviewer replays the cases and records a dated
decision or hold. The project owner still decides whether to adopt the
policy; a recommendation does not approve the row or sign off F0.
