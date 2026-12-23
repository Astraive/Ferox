"""Exercise the stable validator CLI against synthetic, local receipt data."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
CLI = ROOT / "scripts" / "validate-verification-receipt.py"


def fixture(name):
    return json.loads((FIXTURES / f"synthetic-{name}.json").read_text(encoding="utf-8"))


class ReceiptTests(unittest.TestCase):
    def run_cli(self, path, raw=None):
        return subprocess.run(
            [sys.executable, str(CLI), str(path)],
            input=raw,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )

    def validate(self, receipt):
        return self.run_cli("-", json.dumps(receipt))

    def assert_invalid(self, receipt, pointer):
        result = self.validate(receipt)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertTrue(any(line.startswith(f"{pointer}:") for line in result.stderr.splitlines()), result.stderr)

    def test_accepts_synthetic_pass_from_file_without_a_gate_claim(self):
        path = FIXTURES / "synthetic-pass.json"
        before = path.read_bytes()
        result = self.run_cli(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "schemaValid": True,
                "criterionId": "DEMO-IMAGE-001",
                "targetId": "synthetic-bios-console",
                "verdict": "Pass",
            },
        )
        self.assertEqual(path.read_bytes(), before)

    def test_not_run_without_image_digest_remains_not_run(self):
        result = self.run_cli(FIXTURES / "synthetic-not-run.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual(summary["verdict"], "Not run")
        self.assertEqual(summary["targetId"], "synthetic-uefi-console")

    def test_a_reviewed_exclusion_is_its_own_verdict(self):
        result = self.run_cli(FIXTURES / "synthetic-not-applicable.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["verdict"], "Not applicable")

    def test_observed_failure_is_valid_evidence_not_a_schema_failure(self):
        receipt = fixture("pass")
        receipt["observation"]["verdict"] = "Fail"
        receipt["observation"]["result"] = "The synthetic challenge had no response."
        result = self.validate(receipt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["verdict"], "Fail")

    def test_not_applicable_requires_a_scope_rationale(self):
        receipt = fixture("not-run")
        receipt["observation"]["verdict"] = "Not applicable"
        receipt["observation"]["rationale"] = "Excluded from this synthetic qualification."
        result = self.validate(receipt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["verdict"], "Not applicable")
        del receipt["observation"]["rationale"]
        self.assert_invalid(receipt, "/observation/rationale")
        receipt["observation"]["rationale"] = "  "
        self.assert_invalid(receipt, "/observation/rationale")

    def test_missing_criterion_or_target_is_rejected_with_its_field(self):
        for key in ("criterionId", "target"):
            with self.subTest(key=key):
                receipt = fixture("pass")
                del receipt[key]
                self.assert_invalid(receipt, f"/{key}")

    def test_observed_image_or_fixture_without_digest_is_rejected(self):
        for kind in ("image", "fixture"):
            for verdict in ("Pass", "Fail"):
                with self.subTest(kind=kind, verdict=verdict):
                    receipt = fixture("pass")
                    receipt["subject"]["kind"] = kind
                    receipt["observation"]["verdict"] = verdict
                    del receipt["subject"]["sha256"]
                    self.assert_invalid(receipt, "/subject/sha256")

    def test_incomplete_artifact_digest_is_rejected(self):
        receipt = fixture("pass")
        receipt["subject"]["sha256"] = "a" * 63
        self.assert_invalid(receipt, "/subject/sha256")

    def test_mutable_source_and_procedure_revisions_are_rejected(self):
        for key in ("source", "procedure"):
            with self.subTest(key=key):
                receipt = fixture("pass")
                receipt[key]["revision"] = "main"
                self.assert_invalid(receipt, f"/{key}/revision")

    def test_other_schema_major_is_rejected_at_the_version(self):
        receipt = fixture("pass")
        receipt["schemaVersion"] = "2.0"
        self.assert_invalid(receipt, "/schemaVersion")

    def test_invalid_timestamp_is_rejected(self):
        receipt = fixture("pass")
        receipt["observation"]["capturedAt"] = "2026-02-30T00:00:00Z"
        self.assert_invalid(receipt, "/observation/capturedAt")

    def test_dispositions_are_separate_from_observations(self):
        receipt = fixture("pass")
        receipt["dispositions"] = {
            "reviewer": {"decision": "Reviewed synthetic shape", "evidencePointer": "fixture:review"},
            "owner": {"decision": "No gate disposition", "evidencePointer": "fixture:owner-note"},
        }
        result = self.validate(receipt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("dispositions", json.loads(result.stdout))
        receipt["observation"]["owner"] = receipt["dispositions"]["owner"]
        self.assert_invalid(receipt, "/observation")

    def test_ambiguous_duplicate_json_keys_have_no_valid_summary(self):
        raw = json.dumps(fixture("pass")).replace('"Pass"', '"Pass", "verdict": "Fail"', 1)
        result = self.run_cli("-", raw)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertIn("duplicate", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
