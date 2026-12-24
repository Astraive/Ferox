"""The evidence matrix names the virtual machines that the image tests really use."""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("check_evidence", ROOT / "scripts/check-evidence.py")
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)
TEXT = CHECK.MATRIX.read_text(encoding="utf-8")


def receipt(configuration):
    return {"target": {"configuration": configuration}}


class MatrixTargetsTest(unittest.TestCase):
    def setUp(self):
        self.targets = CHECK.matrix_targets(TEXT)

    def test_committed_receipts_come_from_these_machines(self):
        seen = set()
        for path in sorted(ROOT.glob("tests/*/observed/*-receipts.json")):
            for one in json.loads(path.read_text(encoding="utf-8")):
                with self.subTest(path=path.name, criterion=one["criterionId"]):
                    self.assertEqual(CHECK.other_machine(self.targets, one), [])
                configuration = one["target"]["configuration"]
                seen |= {name for name in self.targets if f"accelerator kvm, firmware {name} [" in configuration}
        self.assertEqual(seen, {"bios", "uefi"})

    def test_another_machine_is_named(self):
        for firmware, values in self.targets.items():
            emulator, machine, accelerator, *files = values
            same = f"x86_64 {emulator} (Debian 1), {machine}, {accelerator} (requested kvm), firmware {firmware} [{', '.join(files)}], 2 vCPU"
            self.assertEqual(CHECK.other_machine(self.targets, receipt(same)), [])
            for value, other in ((emulator, f"{emulator}0"), (machine, f"{machine}0"), (files[-1], files[-1][:-1] + "x")):
                with self.subTest(firmware=firmware, other=other):
                    self.assertEqual(CHECK.other_machine(self.targets, receipt(same.replace(value, other))), [value])

    def test_other_routes_have_no_row(self):
        for configuration in ("QEMU 9.0.0, machine pc-q35-9.0, accelerator tcg, firmware uefi [x sha256 0], 2 vCPU",
                              "QEMU 9.0.0, machine pc-i440fx-9.0, accelerator kvm, direct start of vmlinuz-linux, 2 vCPU"):
            self.assertEqual(CHECK.other_machine(self.targets, receipt(configuration)), [])

    def test_each_firmware_needs_a_compared_receipt(self):
        def said(firmware, form="accelerator kvm"):
            emulator, machine, _, *files = self.targets[firmware]
            return firmware, receipt(f"x86_64 {emulator}, {machine}, {form}, firmware {firmware} [{', '.join(files)}], 2 vCPU")
        self.assertEqual(CHECK.other_machines(self.targets, [said("bios"), said("uefi")]), [])
        missing = "no receipt could be compared with BOOT-KVM-UEFI of the matrix"
        self.assertEqual(CHECK.other_machines(self.targets, [said("bios")]), [missing])
        self.assertEqual(CHECK.other_machines(self.targets, [said("bios"), said("uefi", "accel=kvm")]), [missing])

    def test_an_incomplete_table_is_refused(self):
        for text in (TEXT.replace("| `BOOT-KVM-UEFI` |", "| UEFI |"), TEXT.replace("`machine pc-q35-8.2`, ", "")):
            with self.assertRaises(ValueError):
                CHECK.matrix_targets(text)


class InstallRowsTest(unittest.TestCase):
    """The F2 rows, with the words that vm_install_test.py writes into its receipts."""

    def setUp(self):
        self.rows = CHECK.install_rows(TEXT)

    def configuration(self, firmware):
        emulator, machine, accelerator, _, memory, target, sentinel = self.rows[firmware]
        return (f"x86_64 {emulator}, {machine}, {accelerator} (requested kvm), firmware {firmware} [x sha256 0], {memory}, 2 vCPU, "
                f"no network card, {target}, {sentinel}")

    def test_a_receipt_of_the_install_test_fits_one_row(self):
        for firmware in self.rows:
            one = receipt(self.configuration(firmware)) | {"criterionId": "INSTALL-VM"}
            self.assertEqual(CHECK.fitting_rows(self.rows, one), [firmware])
            self.assertEqual(CHECK.without_row(self.rows, [("one", one)]), [])

    def test_another_disk_or_machine_fits_none(self):
        for old, new in (("12 GiB", "8 GiB"), ("virtio", "nvme"), ("12 GiB", "112 GiB"), ("3072 MiB", "2048 MiB"),
                         ("accelerator kvm", "accelerator tcg"), ("64 MiB random sentinel disk", "no other disk")):
            other = receipt(self.configuration("bios").replace(old, new)) | {"criterionId": "RESTORE-VM"}
            with self.subTest(new=new):
                self.assertEqual(CHECK.without_row(self.rows, [("other", other)]), ["other: fits 0 rows of the F2 targets, not one"])

    def test_other_criteria_are_not_judged(self):
        self.assertEqual(CHECK.without_row(self.rows, [("boot", receipt("anything") | {"criterionId": "BOOT-KVM/serial"})]), [])

    def test_an_incomplete_table_is_refused(self):
        with self.assertRaises(ValueError):
            CHECK.install_rows(TEXT.replace("`3072 MiB`", "3 GiB"))


if __name__ == "__main__":
    unittest.main()
