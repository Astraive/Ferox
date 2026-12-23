"""The committed comparisons of a real image: the code repeats each decision from what they hold."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))
from ferox_image import integration  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

OBSERVED = ROOT / "tests/boot/observed"


def read(name: str) -> dict:
    return json.loads((OBSERVED / name).read_text(encoding="utf-8"))


class ComparisonTest(unittest.TestCase):
    def comparison(self, name: str, ticket: str, receipts: str) -> dict:
        """A comparison that says what it is about, and is of the image and the commit of its receipts."""
        value = read(f"{name}-comparison.json")
        self.assertEqual((value["kind"], value["ticket"]), ("ferox-comparison", ticket))
        mine = [receipt for receipt in read(receipts) if receipt["criterionId"].startswith(ticket)]
        self.assertTrue(mine)
        self.assertEqual({(f"sha256:{receipt['subject']['sha256']}", receipt["source"]["revision"]) for receipt in mine},
                         {(value["image"], value["revision"])})
        for field in ("bootGeneration", "providerCalls", "nativeInventory"):
            self.assertTrue(value[field].get("notApplicable") or "notApplicable" not in value[field] and value[field], field)
        return value

    def test_base_input_split(self):
        value = self.comparison("base-input-split", "BRG-001", "live-root-receipts.json")
        control, negative = value["cases"]["control"], value["cases"]["negative"]
        self.assertEqual(control["withoutPayload"]["boot"], control["withPayload"])
        self.assertEqual(negative["refused"], [["boot-needs-optional", negative["hook"], "/usr/bin/scud-sh"]])
        self.assertEqual(negative["boot"]["packages"], control["withPayload"]["packages"])

    def test_prelogin_client_boundary(self):
        value = self.comparison("prelogin-client-boundary", "BRG-002", "integration-bios-receipts.json")
        for name, verdict in (("control", "Pass"), ("negative", "Pass"), ("earlyClient", "Fail")):
            with self.subTest(name):
                case = value["cases"][name]
                self.assertEqual(integration.boundary(case["observation"]), case["judged"])
                self.assertEqual(case["judged"]["verdict"], verdict)

    def test_bare_boot_witness(self):
        value = self.comparison("bare-boot-witness", "BRG-003", "integration-bios-receipts.json")
        locked = {package.name: package.version for package in decode((ROOT / "image/inputs.lock.json").read_bytes()).packages
                  if package.target == "image"}
        for name, verdict in (("control", "absent"), ("negative", "disqualified")):
            with self.subTest(name):
                case = value["cases"][name]
                self.assertEqual(integration.witness(case["observation"], locked), case["judged"])
                self.assertEqual(case["judged"]["verdict"], verdict)
                self.assertEqual(case["judged"]["boot"], "reached the prompt")
                self.assertEqual(case["observation"]["seen"]["inventory"], value["nativeInventory"])

    def test_one_native_inventory(self):
        """The unpacked root and the running systems have the same packages."""
        names = ("base-input-split", "prelogin-client-boundary", "bare-boot-witness")
        self.assertEqual(len({read(f"{name}-comparison.json")["nativeInventory"]["identity"] for name in names}), 1)


if __name__ == "__main__":
    unittest.main()
