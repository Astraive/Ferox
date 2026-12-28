"""The table of test targets agrees with the evidence matrix, the committed receipts and its own document."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))
from ferox_image import admission  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402

SPEC = importlib.util.spec_from_file_location("check_evidence", ROOT / "scripts/check-evidence.py")
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)
DATA = (ROOT / "docs/project/evidence/targets.json").read_bytes()
TOOL = ROOT / "scripts/check-targets.py"


def run(*arguments):
    return subprocess.run([sys.executable, "-B", TOOL, *arguments], capture_output=True, text=True)


class TargetAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.table = admission.decode(DATA)

    def test_admitted_guests_are_the_machines_of_the_matrix(self):
        matrix = CHECK.matrix_targets(CHECK.MATRIX.read_text(encoding="utf-8"))
        admitted = {name: row["machine"] for name, row in self.table["targets"].items() if row["status"] == "admitted"}
        self.assertEqual({name: set(values) for name, values in admitted.items()},
                         {f"x86_64-qemu-{firmware}-kvm-optical": {*values, f"firmware {firmware}"} for firmware, values in matrix.items()})

    def test_receipts_of_an_installation_wait_for_the_owner(self):
        for firmware in ("bios", "uefi"):
            receipts = json.loads((ROOT / f"tests/installer/observed/install-{firmware}-receipts.json").read_text(encoding="utf-8"))
            one = next(item for item in receipts if item["criterionId"] == "INSTALL-VM")
            row = self.table["targets"][one["target"]["id"]]
            with self.subTest(firmware=firmware):
                with self.assertRaisesRegex(Refusal, "not-admitted"):
                    admission.verdict(self.table, row["id"], "install", one)
                row["status"] = "admitted"  # only here: the machine is the one that the row proposes
                self.assertEqual(admission.verdict(self.table, row["id"], "install", one)["verdict"], "Pass")

    def test_a_guest_does_not_answer_for_a_real_workstation(self):
        row = self.table["targets"]["workstation-1"]
        row.update(status="admitted", machine=["Example Workstation 1"])
        wanted = self.table["classes"]["workstation"]["functions"]["developer-shell"]
        self.assertIn("vm", wanted["evidence"])  # so only the row's own modality can refuse it
        seen = {"criterionId": wanted["criteria"][0], "source": {"revision": "0" * 40}, "subject": {"kind": "image", "identity": "made up"},
                "target": {"id": "workstation-1", "modality": "vm", "configuration": "Example Workstation 1"},
                "observation": {"verdict": "Pass"}}
        with self.assertRaisesRegex(Refusal, "wrong-modality"):
            admission.verdict(self.table, "workstation-1", "developer-shell", seen)
        seen["target"]["modality"] = "physical"
        self.assertEqual(admission.verdict(self.table, "workstation-1", "developer-shell", seen)["verdict"], "Pass")

    def test_input_without_its_form_is_refused_and_does_not_crash(self):
        bios = "x86_64-qemu-bios-kvm-optical"
        for receipt in ([], {}, "Pass", {"criterionId": "BOOT-KVM/serial", "target": "a guest"}, {"observation": {"verdict": 1}}):
            with self.subTest(receipt=receipt), self.assertRaises(Refusal):
                admission.verdict(self.table, bios, "live-console", receipt)
        for value in ([], "a request", None, {"target": ["laptop-1"]}):
            with self.subTest(value=value), self.assertRaises(Refusal):
                admission.intake(self.table, value)
        for value in ([], "a record", None):
            with self.subTest(value=value), self.assertRaises(Refusal):
                admission.shareable(self.table, value)

    def test_private_values_are_found_and_versions_are_not(self):
        for value in ("fe80::1", "2001:db8:0:0:0:0:0:1", "02-00-00-00-00-01", "C:\\Users\\example", "~/notes", "10.0.0.1"):
            with self.subTest(value=value), self.assertRaisesRegex(Refusal, "private-value"):
                admission.shareable(self.table, {"firmwareVersion": value})
        for value in ("8.2.2", "2024.02-2", "12:30:45", "1:1.6.12-1", "UEFI 2.70"):
            with self.subTest(value=value):
                admission.shareable(self.table, {"firmwareVersion": value})

    def test_a_wrong_table_is_refused_with_every_place(self):
        document = json.loads(DATA)
        document["targets"][0]["machine"] = []
        document["targets"][1]["class"] = "phone"
        document["targets"][2]["id"] = document["targets"][3]["id"]
        document["classes"][0]["functions"][0]["evidence"] = ["hearsay"]
        document["extra"] = 1
        with self.assertRaises(Refusal) as refused:
            admission.decode(json.dumps(document).encode())
        self.assertEqual(sorted(item.code for item in refused.exception.diagnostics),
                         ["duplicate-identity", "invalid-value", "missing-decision", "unknown-class", "unknown-field"])

    def test_the_command_answers_and_refuses(self):
        listed = run()
        self.assertEqual((listed.returncode, listed.stderr), (0, ""))
        self.assertEqual(len(listed.stdout.splitlines()), len(self.table["targets"]))
        answer = run("verdict", "x86_64-qemu-uefi-kvm-optical", "live-console")
        self.assertEqual(json.loads(answer.stdout)["verdict"], "Not run")
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory, "request.json")
            file.write_text('{"target": "laptop-1"}', encoding="utf-8")
            refused = run("intake", file)
            self.assertEqual((refused.returncode, refused.stdout), (1, ""))
            self.assertIn("/approval: blocked", refused.stderr)
            file.write_text('{"serialNumber": "SN-0001"}', encoding="utf-8")
            refused = run("share", file)
            self.assertEqual(refused.returncode, 1)
            self.assertNotIn("SN-0001", refused.stderr)

    def test_the_document_names_every_class(self):
        text = (ROOT / "docs/architecture/hardware-targets.md").read_text(encoding="utf-8")
        self.assertEqual([name for name in self.table["classes"] if f"| `{name}` |" not in text], [])


if __name__ == "__main__":
    unittest.main()
