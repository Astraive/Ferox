"""Tests of the target policy, of package roots and of the check that looks into package files."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/boot")]

import serial_vm  # noqa: E402
from ferox_image import lock, roots, targets  # noqa: E402
from ferox_image.assets import elf_machine  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402

POLICY = ROOT / "image/targets.json"


class CommittedPolicyTest(unittest.TestCase):
    """The policy, the profile, the lock and the virtual machine tests must not drift apart."""

    def setUp(self):
        self.policy = targets.decode(POLICY.read_bytes())

    def test_the_profile_is_an_approved_target(self):
        requests = targets.profile_requests(ROOT / "image/profile")
        plan = targets.plan(self.policy, requests, lock.decode((ROOT / "image/inputs.lock.json").read_bytes()),
                            ROOT / "image/profile")
        included = [row.id for row in self.policy.rows if row.decision.status == "included"]
        self.assertEqual([row["row"] for row in plan["rows"]], included)

    def test_the_profile_has_no_loader_file_outside_the_plan(self):
        planned = {name for row in self.policy.rows for name in row.files}
        profile = ROOT / "image/profile"
        present = {path.relative_to(profile).as_posix() for directory in ("syslinux", "efiboot")
                   for path in (profile / directory).rglob("*") if path.is_file()}
        self.assertEqual(present, planned)

    def test_the_lock_reads_the_same_architectures(self):
        self.assertEqual(set(self.policy.architectures.values()), set(lock.ARCHITECTURES))

    def test_the_fixtures_are_those_of_the_boot_tests(self):
        fixtures = {row.firmware: [tuple("/" + path for path in item.values()) for item in row.fixtures]
                    for row in self.policy.rows}
        self.assertEqual(fixtures["bios"], [(path,) for path in serial_vm.SEABIOS])
        self.assertEqual(fixtures["uefi"], list(serial_vm.OVMF))

    def test_every_decision_has_its_record(self):
        for row in self.policy.rows:
            self.assertTrue((ROOT / row.decision.record).is_file(), row.id)


class PolicyTest(unittest.TestCase):
    def refused(self, edit) -> list[tuple[str, str]]:
        value = json.loads(POLICY.read_bytes())
        edit(value)
        with self.assertRaises(Refusal) as caught:
            targets.decode(json.dumps(value).encode())
        return [(item.code, item.path) for item in caught.exception.diagnostics]

    def test_wrong_policies(self):
        cases = {
            "alias of two names": (lambda policy: policy["architectures"].append({"name": "amd64", "aliases": []}),
                                   "duplicate-identity", "/architectures/1"),
            "alias without a reason": (lambda policy: policy["architectures"][0]["aliases"][0].pop("reason"),
                                       "missing-field", "/architectures/0/aliases/0/reason"),
            "row for an unknown architecture": (lambda policy: policy["rows"][0].update(architecture="riscv64"),
                                                "unknown-value", "/rows/0/architecture"),
            "unknown status": (lambda policy: policy["rows"][0]["decision"].update(status="maybe"),
                               "unknown-value", "/rows/0/decision/status"),
            "included without a loader": (lambda policy: policy["rows"][0].update(packages=[]),
                                          "missing-field", "/rows/0"),
            "file outside the profile": (lambda policy: policy["rows"][0].update(files=["../x"]),
                                         "invalid-value", "/rows/0/files"),
            "empty fixture": (lambda policy: policy["rows"][0].update(fixtures=[{}]),
                              "invalid-value", "/rows/0/fixtures/0"),
            "two rows for a firmware": (lambda policy: policy["rows"][1].update(firmware="bios"),
                                        "duplicate-identity", "/rows"),
        }
        for name, (edit, code, path) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.refused(edit), [(code, path)])

    def test_a_loader_input_that_is_not_there(self):
        policy = targets.decode(POLICY.read_bytes())
        fixture = ROOT / "tests/evidence/fixtures"
        with self.assertRaises(Refusal) as caught:  # this lock has no boot loader, and this directory no profile
            targets.plan(policy, (targets.Request("x86_64", "x86_64", "bios"),),
                         lock.decode((fixture / "input-lock.json").read_bytes()), fixture)
        self.assertEqual([(item.code, item.subject) for item in caught.exception.diagnostics],
                         [("missing-loader-input", "image:syslinux"),
                          ("missing-loader-input", "profile:syslinux/syslinux.cfg")])


class CommandTest(unittest.TestCase):
    def run_plan(self, *arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-B", ROOT / "scripts/check-image.py", *arguments],
                              capture_output=True, text=True, check=False)

    def test_plan_and_refusals(self):
        run = self.run_plan("--architecture", "amd64", "plan", "--firmware", "uefi")
        self.assertEqual([row["row"] for row in json.loads(run.stdout)["rows"]], ["x86_64-uefi"], run.stderr)
        for arguments, code in ((("plan", "--firmware", "uefi-secure-boot"), "out-of-scope"),
                                (("plan", "--firmware", "coreboot"), "unsupported-firmware"),
                                (("--architecture", "x64", "plan"), "unknown-architecture"),
                                (("fixtures", "--root", str(ROOT / "docs")), "fixture-unavailable")):
            with self.subTest(code):
                run = self.run_plan(*arguments)
                self.assertEqual((run.returncode, run.stdout), (1, ""))
                self.assertIn(f": {code}: ", run.stderr)


class RootTest(unittest.TestCase):
    def test_links_stay_inside_the_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "root"
            (root / "usr/lib").mkdir(parents=True)
            (root / "usr/lib/library").write_text("x")
            (Path(directory) / "outside").write_text("x")
            for name, link in (("lib", "usr/lib"), ("absolute", "/usr/lib/library"), ("up", "../../../outside"),
                               ("loop", "loop")):
                (root / name).symlink_to(link)
            self.assertEqual(roots.locate(root, "/lib/library"), root / "usr/lib/library")
            self.assertEqual(roots.locate(root, "absolute"), root / "usr/lib/library")
            for name in ("up", "loop", "../outside", "lib/none"):
                self.assertIsNone(roots.locate(root, name), name)

    def test_a_root_needs_exactly_one_package_manager(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(Refusal, "unclear-root"):
            roots.read_root(Path(directory), "var/lib/pacman/local")


class ElfTest(unittest.TestCase):
    def test_machines(self):
        def head(size: int, order: int, machine: int) -> bytes:
            return b"\x7fELF" + bytes((size, order)) + bytes(12) + machine.to_bytes(2, "big" if order == 2 else "little")

        self.assertEqual([elf_machine(data) for data in (head(2, 1, 62), head(1, 1, 62), head(1, 2, 20),
                                                         head(2, 1, 183), head(2, 1, 999), b"\x7fELF", b"#!/bin/sh")],
                         ["x86_64", "x32", "ppc", "aarch64", "elf-machine-999", None, None])


if __name__ == "__main__":
    unittest.main()
