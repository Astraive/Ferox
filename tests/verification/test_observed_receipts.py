"""The committed receipts of the live system's virtual machine tests keep the receipt's form and hang together."""
import importlib.util
import json
from pathlib import Path
import re
import sys
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))
from ferox_image import fixtures  # noqa: E402

OBSERVED = ROOT / "tests/boot/observed"
INSTALLED = ROOT / "tests/installer/observed"
# The draft tickets of F2 that a virtual machine can answer, and what only one of the two firmwares can show.
INSTALLER_TICKETS = {"DOCX-002", "INS-002", "INS-005", "INS-007", "INS-008", "INS-009", "INS-010", "INS-012", "INS-013", "INS-014", "INS-015", "INS-016",
                     "INS-017", "INS-018", "INS-019", "INS-021", "INSTALL-VM", "PRESERVE-USER-DATA", "REC-001", "REC-002", "REC-003", "REC-004", "REC-005",
                     "REC-006", "REC-007", "REC-008", "REC-009", "REC-010", "REC-011", "RESTORE-VM", "VER-006"}
ONE_FIRMWARE = {"INS-019/bios": "bios", "INS-019/without-the-choice": "uefi", "INS-019/with-the-choice": "uefi", "INS-019/refused-by-the-firmware": "uefi"}
SPEC = importlib.util.spec_from_file_location("validator", ROOT / "scripts/validate-verification-receipt.py")
VALIDATOR = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATOR)
SPEC = importlib.util.spec_from_file_location("check_evidence", ROOT / "scripts/check-evidence.py")
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)
SCHEMA = Draft202012Validator(json.loads(VALIDATOR.SCHEMA.read_text(encoding="utf-8")), format_checker=VALIDATOR.FORMATS)


class ObservedReceiptsTest(unittest.TestCase):
    def test_form_verdict_and_origin(self):
        files = sorted((*OBSERVED.glob("*-receipts.json"), *INSTALLED.glob("*-receipts.json")))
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
        for path in (*OBSERVED.glob("*-receipts.json"), *INSTALLED.glob("*-receipts.json"), *(ROOT / "tests/image/observed").glob("*-receipts.json")):
            for receipt in json.loads(path.read_text(encoding="utf-8")):
                self.assertEqual(fixtures.misused(register, receipt), [], path.name)

    def test_both_firmwares_have_the_same_cases(self):
        cases = {}
        for path in OBSERVED.glob("*-receipts.json"):
            for receipt in json.loads(path.read_text(encoding="utf-8")):
                if receipt["target"]["modality"] == "vm":
                    cases.setdefault(receipt["criterionId"], set()).add(receipt["target"]["id"])
        # A medium without its BIOS catalog says nothing about UEFI, and one without its EFI image nothing about BIOS.
        for firmware, criteria in {"bios": ("OSB-284/intact", "OSB-284/no-catalog"), "uefi": ("OSB-285/intact", "OSB-285/no-efi-image")}.items():
            for criterion in criteria:
                self.assertEqual(cases.pop(criterion), {f"x86-64-qemu-{firmware}-kvm-optical"}, criterion)
        self.assertEqual({len(targets) for targets in cases.values()}, {2}, cases)

    def test_the_installer_receipts_are_about_one_image(self):
        """All parts of one run, on both firmwares, with every ticket. The matrix has the machines of an installation."""
        receipts = [receipt for path in sorted(INSTALLED.glob("*-receipts.json")) for receipt in json.loads(path.read_text(encoding="utf-8"))]
        self.assertEqual(len({(receipt["subject"]["sha256"], receipt["source"]["revision"], receipt["observation"]["evidencePointer"].split(",")[0])
                              for receipt in receipts}), 1)
        self.assertEqual({receipt["criterionId"].split("/")[0] for receipt in receipts}, INSTALLER_TICKETS)
        seen = {}
        for receipt in receipts:
            firmware = re.search(r", firmware (bios|uefi) ", receipt["target"]["configuration"])[1]
            self.assertNotIn(firmware, seen.setdefault(receipt["criterionId"], set()), receipt["criterionId"])
            seen[receipt["criterionId"]].add(firmware)
        self.assertEqual({criterion: found for criterion, found in seen.items() if found != {"bios", "uefi"}},
                         {criterion: {firmware} for criterion, firmware in ONE_FIRMWARE.items()})
        rows = CHECK.install_rows(CHECK.MATRIX.read_text(encoding="utf-8"))
        self.assertEqual(CHECK.without_row(rows, [(receipt["criterionId"], receipt) for receipt in receipts]), [])


if __name__ == "__main__":
    unittest.main()
