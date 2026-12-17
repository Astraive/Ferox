# Proving an interactive serial shell

This paper protocol for [OSB-011](https://github.com/Astraive/Ferox/issues/22)
uses the reviewed [OSB-009 guest study](select-a-first-guest-architecture-using-available-evidence.md)
and [FND-002 boot matrix](boot-and-recovery-evidence-matrix.md).
It defines the evidence to keep; it approves no test or target. No ISO was
built or booted for this study.

## Minimum checkpoint

Before an approved run, bind the run and console IDs to the exact source
revision, ISO checksum, machine, accelerator, firmware, media and serial
endpoint. Record the operator, reviewer role and stop condition. The candidate
paper route is x86_64 QEMU `pc-i440fx-10.0`, SeaBIOS, TCG, read-only optical
media and `ttyS0,115200n8`. An alternate mode needs its own evidence, as described
in the [execution-class rubric](set-rules-for-software-emulated-versus-accelerated-evidence.md).

Collect these observations in order on one uninterrupted console session:

1. Receive the expected **shell prompt** on the declared console, after any
   required login. A boot log, login prompt, or complete banner is not a shell.
2. Send a harmless test command with a fresh run-bound nonce after that prompt.
   Capture TX as well as RX. Choose a format that makes the expected output
   different from the command text, for example a formatted nonce plus a shell
   arithmetic result. TX alone does not prove the guest processed the input.
3. Receive the exact expected result as a distinct output line on the same
   console and session before the pinned stop. Command echo, old transcript
   lines, nearby log messages and output on another console do not count.

Preserve direction, observation order, target identity and exclusion reasons in
an attributable, sanitized trace. Do not stitch evidence across restarts or
reuse a nonce on a retest. If a transcript lacks any checkpoint event, classify
it as **incomplete**. If an approved attempt ends with missing proof, apply
FND-002's rule for failed evidence; an unattempted run stays **Not run**. A
complete checkpoint is one functional observation, not an ISO, install,
restore, hardware compatibility, performance or gate sign-off.

## Reproduce the paper verdicts

[The fixture](examples/osb-011.json) models ordered records as
`[session, console, direction, content]` using the OSB-009 tuple from Ferox
`145c8b4a236f1cf45668db1e67520af2f713804b`. All events model a capture before the stop condition. There is no real ISO
digest or observed runtime evidence. Replay from the repository root:

```python
import json
from pathlib import Path

root = Path("docs/architecture/target-contract/examples")
study = json.loads((root / "osb-011.json").read_text(encoding="utf-8"))
input_boot = json.loads((root / "osb-009.json").read_text(encoding="utf-8"))["boot"]
assert study["synthetic"] is True and study["artifactSha256"] is None
assert study["console"] == input_boot["console"]
assert len({case["nonce"] for case in study["cases"]}) == len(study["cases"])

for case in study["cases"]:
    nonce = case["nonce"]
    command = rf'''printf 'FEROX-%s:%s\n' '{nonce}' "$((6 * 7))"'''
    required = [("rx", study["shellPrompt"]), ("tx", command), ("rx", f"FEROX-{nonce}:42")]
    matched = 0
    for session, console, direction, content in case["events"]:
        if (session, console) != (case["session"], study["console"]):
            continue
        if (direction, content) == required[matched]:
            matched += 1
            if matched == len(required):
                break
    verdict = "checkpoint-complete" if matched == len(required) else "incomplete"
    assert verdict == case["expected"], case["id"]
    print(case["id"], verdict)
```

The reference case models an RX shell prompt, TX challenge and distinct RX
response in sequence. The contrasting case contains a complete login banner
but no shell response. Additional negative cases use command echo, another
session, or a stale nonce. An independent reviewer should repeat the replay and
record the exact input revision, separate verdicts, limitations and dated
review decision. Actual Ferox boot evidence remains **Not run**.
