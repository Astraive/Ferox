# Collect evidence from a fresh checkout

Use an approved throwaway checkout. This walkthrough reads two committed
examples. It does not boot a guest, inspect a device, install packages,
publish an artifact, or change a GitHub issue or Project.

## 1. Confirm the work and the revision

1. Open the assigned Ferox issue. Copy its stable ID and exact acceptance
   criterion. Check its milestone, hard prerequisites, applicability, and
   approved target and procedure. A related issue is not a dependency.
   A scope exclusion needs an owner and reason; a missing tool is not an
   exclusion.
2. From the repository root, record the full checkout revision and any local
   changes. These commands do not change tracked files:

   ```sh
   git rev-parse --verify HEAD
   GIT_OPTIONAL_LOCKS=0 git status --short
   ```

   If there are unexpected changes, do not attribute results to the clean
   commit. Preserve them and use a separate approved checkout. Never switch,
   reset, or clean another contributor's working tree.
3. Confirm your role. A contributor records the exact observation and limits.
   An independent reviewer reproduces it. The project owner decides
   applicability and gate disposition. See the
   [acceptance gate rules](../project/management/delivery/acceptance-gates.md).

## 2. Find and reproduce the two examples

| Example | What it shows | What it does not show |
| --- | --- | --- |
| [Planning receipt](../../tests/verification/fixtures/planning-reference-limit.json) | A paper check of the [FND-002 fixture](../architecture/target-contract/examples/fnd-002.json), row `reference-only`. The paper criterion passes because Ferox stays **Not run**, even though the example records a successful reference-guest console. | A Ferox image ran, firmware was verified, or a phase gate passed. |
| [Synthetic runtime-shaped receipt](../../tests/verification/fixtures/synthetic-pass.json) | A synthetic console transcript with a matching challenge and response. The [receipt contract](../project/management/delivery/verification-receipts.md#reproduce-the-synthetic-evidence) maps the pointer to the exact transcript and procedure. | An actual runtime result or support on a real device, VM, firmware path, or another target. |

If Git, Python 3.11 or later, and the
[local validator dependency](../../tests/verification/requirements.txt) are
already available, run these commands from the repository root:

```sh
python3 scripts/validate-verification-receipt.py tests/verification/fixtures/planning-reference-limit.json
python3 scripts/validate-verification-receipt.py tests/verification/fixtures/synthetic-pass.json
python3 -B -m unittest discover -s tests/verification -p test_contributor_preflight.py -v
python3 -B -m unittest discover -s tests/verification -p test_synthetic_evidence.py -v
```

The planning check hashes the exact Git blob and checks only the specified
paper classification. The synthetic runtime check hashes the transcript and
procedure and tests the challenge/response pair. A schema-valid receipt is
not an attestation. Retain the criterion, checkout revision, artifact digest,
target and modality, procedure revision, result, evidence pointer, and
limitations together. Keep reviewer and owner dispositions separate.

To see missing evidence fail, run this negative check. It removes the
runtime-shaped example's digest in memory; it never edits the fixture.

```sh
python3 -B - <<'PY'
import json
from pathlib import Path
import subprocess
import sys

receipt = json.loads(Path("tests/verification/fixtures/synthetic-pass.json").read_text(encoding="utf-8"))
del receipt["subject"]["sha256"]
result = subprocess.run(
    [sys.executable, "scripts/validate-verification-receipt.py", "-"],
    input=json.dumps(receipt), text=True, capture_output=True, check=False,
)
if result.returncode != 1 or not any(
    line.startswith("/subject/sha256:") for line in result.stderr.splitlines()
):
    raise SystemExit(result.stderr or "Expected the missing artifact identity to be refused.")
print(result.stderr, end="")
PY
```

The result must reject the record at `/subject/sha256`. Do not use an
inadequate record to complete a criterion or claim support.

## 3. Record a blocker instead of substituting evidence

- **No Git:** Read the approved pinned repository revision and examples in
  a read-only view. Without the exact local checkout and Git blob, leave the
  local provenance and reproduction checks **Not run**.
- **No Python or validator dependency:** Read the sanitized JSON and transcript
  as text. Leave validation and replay **Not run**; do not install
  dependencies as part of this walkthrough.
- **No approved target, runner, or exact artifact:** Leave the corresponding
  runtime criterion **Not run** or record the named blocker. A lab run of
  another distro remains lab evidence only. Use **Fail** for an actual
  scoped failed test and **Not applicable** only for a reasoned scope exclusion.

Stage only the authorized, sanitized review record in the approved scratch
checkout, by exact path and after checking the diff. Do not stage private logs,
credentials, real device identifiers, guest images, or local backlog files.
If you were only asked to inspect evidence, leave the index untouched.
