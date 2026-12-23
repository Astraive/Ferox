"""The committed receipts of the live system's virtual machine tests keep the receipt's form and hang together."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))
from ferox_image import fixtures  # noqa: E402

OBSERVED = ROOT / "tests/boot/observed"
SPEC = importlib.util.spec_from_file_location("validator", ROOT / "scripts/validate-verification-receipt.py")
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)
SCHEMA = Draft202012Validator(json.loads(VALIDATOR.SCHEMA.read_text(encoding="utf-8")), format_checker=VALIDATOR.FORMATS)


class ObservedReceiptsTest(unittest.TestCase):
    def test_form_verdict_and_origin(self):
        files = sorted(OBSERVED.glob("*-receipts.json"))
        self.assertTrue(files)
        for path in files:
            receipts = json.loads(path.read_text(encoding="utf-8"))
            for receipt in receipts:
                with self.subTest(file=path.name, criterion=receipt["criterionId"]):
                    self.assertEqual(VALIDATOR.diagnostics(SCHEMA.iter_errors(receipt)), [])
                    self.assertEqual(receipt["observation"]["verdict"], "Pass")
                    self.assertRegex(receipt["observation"]["evidencePointer"], r"/actions/runs/\d+")
            # One file is one run of one image.
            self.assertEqual(len({(receipt["subject"]["sha256"], receipt["source"]["revision"],
                                   receipt["observation"]["evidencePointer"]) for receipt in receipts}), 1, path.name)

    def test_firmware_is_registered(self):
        register = fixtures.decode((ROOT / "tests/boot/fixtures.json").read_bytes())
        for path in (*OBSERVED.glob("*-receipts.json"), *(ROOT / "tests/image/observed").glob("*-receipts.json")):
            for receipt in json.loads(path.read_text(encoding="utf-8")):
                self.assertEqual(fixtures.misused(register, receipt), [], path.name)

    def test_both_firmwares_have_the_same_cases(self):
        cases = {}
        for path in OBSERVED.glob("*-receipts.json"):
            for receipt in json.loads(path.read_text(encoding="utf-8")):
                if receipt["target"]["modality"] == "vm":
                    cases.setdefault(receipt["criterionId"], set()).add(receipt["target"]["id"])
        self.assertEqual({len(targets) for targets in cases.values()}, {2}, cases)


if __name__ == "__main__":
    unittest.main()
