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
