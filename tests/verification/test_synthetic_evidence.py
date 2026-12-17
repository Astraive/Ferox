"""Offline reproduction procedure for the checked-in synthetic console receipt."""

from hashlib import sha256
import json
from pathlib import Path
import re
import unittest


PROCEDURE = Path(__file__).resolve()
FIXTURES = PROCEDURE.parent / "fixtures"
TRANSCRIPT = FIXTURES / "console-result.txt"
POINTER = "synthetic-fixture:console-result"
TRANSCRIPT_PATTERN = rb"challenge (FEROX-RECEIPT-01)\nresponse \1\n"


def reproduce_console(artifact, expected_sha256):
    """Check exact bytes, then assess this one synthetic procedure."""
    if sha256(artifact).hexdigest() != expected_sha256:
        raise ValueError("artifact digest mismatch")
    if re.fullmatch(TRANSCRIPT_PATTERN, artifact) is None:
        raise ValueError("challenge and response do not match the expected session")
    return "Pass"


class SyntheticEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.receipt = json.loads((FIXTURES / "synthetic-pass.json").read_text(encoding="utf-8"))
        self.artifact = TRANSCRIPT.read_bytes()

    def test_reproduces_committed_receipt_from_bound_artifact_and_procedure(self):
        observation = self.receipt["observation"]
        self.assertEqual(observation["evidencePointer"], POINTER)
        self.assertEqual(self.receipt["subject"]["identity"], TRANSCRIPT.name)
        self.assertEqual(self.receipt["procedure"]["id"], "synthetic-console-procedure")
        self.assertEqual(self.receipt["procedure"]["revision"], sha256(PROCEDURE.read_bytes()).hexdigest())
        self.assertEqual(reproduce_console(self.artifact, self.receipt["subject"]["sha256"]), observation["verdict"])

    def test_byte_change_cannot_reuse_the_receipt_digest(self):
        altered = self.artifact + b"\n"
        with self.assertRaisesRegex(ValueError, "artifact digest mismatch"):
            reproduce_console(altered, self.receipt["subject"]["sha256"])

    def test_wrong_response_fails_even_with_matching_byte_digest(self):
        wrong = self.artifact.replace(b"response FEROX-RECEIPT-01", b"response FEROX-RECEIPT-02")
        self.assertNotEqual(wrong, self.artifact)
        with self.assertRaisesRegex(ValueError, "challenge and response"):
            reproduce_console(wrong, sha256(wrong).hexdigest())


if __name__ == "__main__":
    unittest.main()
