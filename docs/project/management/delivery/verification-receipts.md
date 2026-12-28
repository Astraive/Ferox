# Verification receipts

A [v1.0 receipt](../../../../tests/verification/receipt.schema.json) describes
one criterion, source revision, subject, target, procedure, and observation.
It is not the [acceptance gate](acceptance-gates.md) or a release decision.

- Record the full source and procedure revision, the subject identity, and the
  exact target ID, modality, and configuration. A recorded **Pass** or **Fail**
  on an image or fixture also requires its SHA-256. If the artifact was needed
  but unavailable, record **Not run**, not an observed failure.
- Record the UTC capture time, the evidence pointer, the observed result, and
  explicit limitations. An empty limitations list means the recorder
  explicitly found none for this observation, not that limits were omitted.
  Use **Not applicable** only for a scoped exclusion; both **Not run** and
  **Not applicable** require a rationale.
- Reviewer and owner dispositions, if recorded, each point to their own
  decision evidence. They are separate from the observation and do not
  change its verdict.
- Give a separate receipt to each exact subject and target. A reviewer must
  inspect the cited evidence and confirm the recorded identities and scope.
  A copied receipt cannot qualify a different target, phase, or rerun.

For checks of repository tools on committed fixtures, start from an
[evidence record](evidence-records.md). It can write these receipts.

## Local checks

Use Python 3.11 or later with the [validator dependency](../../../../tests/verification/requirements.txt)
already available in the local environment. For an offline workstation,
provision it from your approved local wheel set before running the commands.
Validation neither connects to a service nor opens an evidence pointer.

```sh
python3 scripts/validate-verification-receipt.py tests/verification/fixtures/synthetic-pass.json
python3 scripts/validate-verification-receipt.py tests/verification/fixtures/synthetic-not-run.json
python3 -B -m unittest discover -s tests/verification
```

The validator accepts a local path or `-` for standard input. Exit `0`
means only that the recorded fields conform to this schema. The JSON summary
reports the original verdict and exact criterion and target IDs; it does
not attest to those claims. Exit `1` means the input is rejected and error
locations use JSON Pointer. For a read or bundled schema error, exit `2`
means validation did not complete. The examples are synthetic; neither is
Ferox build, boot, or hardware evidence.

## Who stopped a start

`boot_test.py` writes `diagnostic.json` beside each receipt and prints it when the result is no **Pass**. It says how far the start came and who stopped it, without the names and paths of the computer that ran it. Its receipt has a **Fail** only for a guest. When the harness stopped, the console was lost before the guest ended, QEMU itself died, or QEMU had another accelerator than the one asked for, the result is **Not run** with that reason, and the exit status is 2. What the guest had said before that still counts.

| Outcome | Meaning |
| --- | --- |
| `usable-shell` | Every stage was confirmed, up to the fresh answer of a shell. |
| `guest-failed` | The guest reported a failure or ended by itself. `failure` names the stage. |
| `unverified` | Nothing failed, but a stage or the end was not seen. `cause` is `observation` (the time was over), `harness`, `capture` or `infrastructure` (QEMU ended, and neither the guest nor the test had asked for it). |
| `not-started` | No guest ran. `cause` is `plan` (no row of [targets.json](../../../../image/targets.json) allows the machine), `medium` (the ISO is damaged or another one) or `infrastructure` (firmware, QEMU or KVM is missing, or QEMU reports another accelerator). |

`lastConfirmed` is the last stage without a gap before it, and `nextUnknown` the one after it, also when something later was seen. The stages are in `tests/boot/attempts.py`. `facts.json` has the plan, the devices that QEMU reported and the steps of the machine's life.

`tests/boot/media_check.py ISO --build-receipt FILE` reads an ISO without starting it, and names the first damaged part: its length, the BIOS catalog, the EFI image, the initial archive or the packed root. `tests/boot/media_fault_test.py` damages one part of a copy at a time, starts it, and starts the unchanged ISO after it. A fault without that healthy start is inconclusive.

## Read a serial trace

Each start of a virtual machine test keeps `transcript.jsonl`: every byte of the console, what was typed, and at last why the capture ended. That file is the evidence, by its digest. `tests/boot/trace_view.py` makes it readable and names the lines that decide.

```sh
python3 -B tests/boot/trace_view.py results/boot-bios/transcript.jsonl --receipt results/boot-bios/receipt.json --index index.json
```

| Outcome | Meaning |
| --- | --- |
| `complete` | A shell answered a fresh question, nothing failed, and the capture has its end. Only this one is eligible as evidence of a usable console. |
| `failed` | The firmware, the loader or the kernel failed, or the guest reset by itself, also after an answer. |
| `incomplete` | The capture was cut off, or nothing answered. |
| `blocked` | The trace or its receipt does not say what was observed. |

`--redact` takes a file of reviewed rules, each with a pattern, a word to put there and a reason. A rule that would change a line which decides is refused. The boot test turns a Pass into a Fail when its trace is not complete. The cases are in the record of [VER-003](../../../../tests/evidence/records/ver-003.json).

## Reproduce the synthetic evidence

The `synthetic-fixture:console-result` pointer names the committed
[transcript](../../../../tests/verification/fixtures/console-result.txt).
The receipt records the SHA-256 of those exact bytes and the SHA-256 of the
[test procedure](../../../../tests/verification/test_synthetic_evidence.py)
as its procedure revision. The source revision identifies the baseline
Ferox evidence matrix, not a boot image.

From the repository root, run:

```sh
python3 -B -m unittest discover -s tests/verification -p test_synthetic_evidence.py -v
```

This separate, local procedure verifies both digests and confirms that the
fixed challenge has its expected response. Altered bytes fail the digest
check. A wrong response still fails when its own digest matches. The
`synthetic-fixture:missing-input` pointer refers to the not-run receipt's own
rationale: no image bytes or target result exist in that example.
The generic validator does not open either pointer.
