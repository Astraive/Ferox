"""Reproduce the planning receipt's evidence boundary from a cold checkout."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ROOT / "tests/verification/fixtures/planning-reference-limit.json"
MATRIX = "docs/architecture/target-contract/examples/fnd-002.json"


class ContributorPreflightTests(unittest.TestCase):
    def test_planning_receipt_reproduces_reference_only_classification(self):
        self.assertTrue(RECEIPT.is_file(), "a contributor needs a committed planning receipt")
        checked = subprocess.run(
            [sys.executable, "scripts/validate-verification-receipt.py", str(RECEIPT)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(checked.returncode, 0, checked.stderr)
        summary = json.loads(checked.stdout)
        self.assertEqual(summary["verdict"], "Pass")
        self.assertEqual(summary["targetId"], "paper-reference-scope")
        receipt = json.loads(RECEIPT.read_text(encoding="utf-8"))
        self.assertEqual(receipt["target"]["modality"], "paper")
        self.assertEqual(receipt["subject"]["identity"], MATRIX)
        self.assertEqual(receipt["observation"]["evidencePointer"], MATRIX + "#reference-only")
        raw = subprocess.check_output(["git", "show", f"HEAD:{MATRIX}"], cwd=ROOT, timeout=10)
        self.assertEqual(receipt["subject"]["sha256"], sha256(raw).hexdigest())
        matrix = json.loads(raw)
        self.assertIs(matrix["synthetic"], True)
        row, = (case for case in matrix["cases"] if case["id"] == "reference-only")
        self.assertIs(row["reference_interactive_serial"], True)
        self.assertIs(row["attempted"], False)
        self.assertEqual(row["expected"], "Not run")


if __name__ == "__main__":
    unittest.main()
