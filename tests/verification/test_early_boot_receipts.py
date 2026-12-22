"""The committed receipts of the early boot test keep the receipt's form and come from one run of one image."""
import importlib.util
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
OBSERVED = ROOT / "tests/image/observed/early-boot-receipts.json"
SPEC = importlib.util.spec_from_file_location("validator", ROOT / "scripts/validate-verification-receipt.py")
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)
SCHEMA = Draft202012Validator(json.loads(VALIDATOR.SCHEMA.read_text(encoding="utf-8")), format_checker=VALIDATOR.FORMATS)
CASES = {"SYS-002/early-needs", "SYS-003/early-modules-and-firmware", "OSB-121/contents", "OSB-127/other-orders",
         "OSB-127/changed-mode", "OSB-128/read-back", "OSB-128/truncated", "OSB-130/early-marker", "OSB-130/no-initramfs",
         "OSB-130/usb-drive"}


class EarlyBootReceiptsTest(unittest.TestCase):
    def test_form_verdict_and_origin(self):
        receipts = json.loads(OBSERVED.read_text(encoding="utf-8"))
        self.assertEqual({receipt["criterionId"] for receipt in receipts}, CASES)
        self.assertEqual(len(receipts), len(CASES))
        for receipt in receipts:
            with self.subTest(criterion=receipt["criterionId"]):
                self.assertEqual(VALIDATOR.diagnostics(SCHEMA.iter_errors(receipt)), [])
                self.assertEqual(receipt["observation"]["verdict"], "Pass")
                self.assertRegex(receipt["observation"]["evidencePointer"], r"/actions/runs/\d+")
        self.assertEqual(len({(receipt["subject"]["sha256"], receipt["source"]["revision"], receipt["procedure"]["revision"],
                               receipt["observation"]["evidencePointer"]) for receipt in receipts}), 1)


if __name__ == "__main__":
    unittest.main()
