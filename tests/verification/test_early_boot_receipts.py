"""The committed receipts of the early boot and live root tests keep the receipt's form, each file from one run of one image."""
import importlib.util
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
OBSERVED = ROOT / "tests/image/observed"
SPEC = importlib.util.spec_from_file_location("validator", ROOT / "scripts/validate-verification-receipt.py")
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)
SCHEMA = Draft202012Validator(json.loads(VALIDATOR.SCHEMA.read_text(encoding="utf-8")), format_checker=VALIDATOR.FORMATS)
CASES = {
    "early-boot": {
        "BLD-013/shared-payload", "SYS-002/early-needs", "SYS-003/early-modules-and-firmware", "OSB-121/contents",
        "OSB-127/other-orders", "OSB-127/changed-mode", "OSB-128/read-back", "OSB-128/truncated", "OSB-130/early-marker",
        "OSB-130/no-initramfs", "OSB-130/usb-drive"},
    "live-root-faults": {
        "SYS-005/missing-medium", "SYS-005/two-media", "SYS-005/corrected", "SYS-005/corrected-in-memory",
        "SYS-005/signature-check", "OSB-143/one-medium", "OSB-143/no-medium", "OSB-144/two-names",
        "OSB-144/two-media", "OSB-145/held-identity", "OSB-145/unplugged", "OSB-146/stable-medium", "OSB-146/replaced-disc",
        "OSB-147/named-payload", "OSB-147/no-payload", "OSB-148/complete-read", "OSB-148/cut-medium", "OSB-148/short-file",
        "OSB-148/altered-byte", "OSB-149/approved-format", "OSB-149/other-format", "OSB-150/small-file", "OSB-150/full-layer",
        "OSB-151/one-handover", "OSB-151/failed-init", "OSB-151/no-init"}}


class EarlyBootReceiptsTest(unittest.TestCase):
    def test_form_verdict_and_origin(self):
        for name, cases in CASES.items():
            receipts = json.loads((OBSERVED / f"{name}-receipts.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(receipt["criterionId"] for receipt in receipts), sorted(cases))
            for receipt in receipts:
                with self.subTest(criterion=receipt["criterionId"]):
                    self.assertEqual(VALIDATOR.diagnostics(SCHEMA.iter_errors(receipt)), [])
                    self.assertEqual(receipt["observation"]["verdict"], "Pass")
                    self.assertRegex(receipt["observation"]["evidencePointer"], r"/actions/runs/\d+")
            self.assertEqual(len({(receipt["subject"]["sha256"], receipt["source"]["revision"], receipt["procedure"]["revision"],
                                   receipt["observation"]["evidencePointer"]) for receipt in receipts}), 1, name)


if __name__ == "__main__":
    unittest.main()
