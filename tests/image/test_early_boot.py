"""Tests of the early boot policy, the initramfs reader and the module lookup."""
from dataclasses import replace
from pathlib import Path
import gzip
import io
import json
import lzma
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/evidence")]

import early_fixture as fixture  # noqa: E402
from ferox_image import early_boot, initramfs, kernel, modules  # noqa: E402
from ferox_image.documents import Refusal, canonical_bytes, parse_json  # noqa: E402
from ferox_image.initramfs import Member  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

POLICY = ROOT / "image/early-boot.json"
HOOK = ROOT / "image/profile/airootfs/etc/initcpio/install/ferox-live"
CHECK = ROOT / "scripts/check-early-boot.py"


class RefusalCase(unittest.TestCase):
    def refused(self, action) -> list[tuple[str, str, str | None]]:
        with self.assertRaises(Refusal) as caught:
            action()
        return [(item.code, item.path, item.subject) for item in caught.exception.diagnostics]


class PolicyTest(RefusalCase):
    def setUp(self):
        self.value = parse_json(POLICY.read_bytes())
        self.policy = early_boot.decode(POLICY.read_bytes())
        self.review = kernel.decode_review((ROOT / "image/kernel/review.json").read_bytes())

    def test_the_hook_adds_the_reviewed_drivers(self):
        lines = re.findall(r"^ *map add_module (.+)$", HOOK.read_text(), re.MULTILINE)
        added = set(subprocess.run(["bash", "-c", f"echo {' '.join(lines)}"], capture_output=True, text=True,
                                   check=True).stdout.split())
        config = (ROOT / "image/kernel/config.x86_64").read_text()
        needed = set(early_boot.early_modules(self.policy, self.review))
        # The rest of the needed drivers is built in, or comes with the archiso hook.
        self.assertEqual(needed - added, {"ahci", "sd_mod", "xhci_pci", "cdrom", "dm_snapshot"})
        self.assertLessEqual(added, needed)
        for option in ("CONFIG_SATA_AHCI", "CONFIG_BLK_DEV_SD", "CONFIG_USB_XHCI_PCI"):
            self.assertIn(f"\n{option}=y\n", config)

    def test_every_firmware_package_has_a_disposition(self):
        lock = decode((ROOT / "image/inputs.lock.json").read_bytes())
        shipped = {package.name for package in lock.packages if package.target == "image"
                   and (package.name.startswith("linux-firmware-") or package.name in ("intel-ucode", "wireless-regdb"))}
        self.assertEqual(self.policy.late_firmware.keys(), shipped - {"linux-firmware-whence"})  # only license texts

    def test_wrong_fields_are_named(self):
        self.value["stages"][2].pop("opens")
        self.value["transports"][0]["status"] = "maybe"
        self.value["archive"] = "brotli"
        self.assertEqual(self.refused(lambda: early_boot.decode(canonical_bytes(self.value))), [
            ("unknown-value", "/archive", None), ("unknown-value", "/transports/0/status", None),
            ("invalid-value", "/stages", None)])

    def test_a_need_without_a_stage_is_reported(self):
        policy = replace(self.policy, stages=tuple(replace(stage, needs=tuple(
            name for name in stage.needs if name != "CONFIG_ISO9660_FS")) for stage in self.policy.stages))
        files = frozenset(path for item in self.review.facilities for path in item.modules.values())
        places = early_boot.Places(kernel.read_options((ROOT / "image/kernel/config.x86_64").read_bytes()), files)
        self.assertEqual(self.refused(lambda: early_boot.sequence(policy, self.review, fixture.TARGET, places)),
                         [("unplaced-need", "/stages", "CONFIG_ISO9660_FS")])


class ReaderTest(RefusalCase):
    def setUp(self):
        self.members = [Member("etc", 0o40755, 0, 0, 0, b""), Member("etc/name", 0o100600, 1, 2, 3, b"ferox"),
                        Member("name", 0o120777, 0, 0, 0, b"etc/name")]
        self.plain = fixture.cpio(self.members)

    def test_parts_and_encodings(self):
        for name, pack in (("gzip", gzip.compress), ("xz", lzma.compress), ("zstd", fixture.zstd)):
            with self.subTest(name):
                archive = initramfs.read_archive(self.plain + bytes(512) + pack(self.plain))
                self.assertEqual([encoding for encoding, _ in archive.segments], ["none", name])
                self.assertEqual(archive.members, {member.name: member for member in self.members})

    def test_a_program_of_the_system_reads_the_same(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "archive").write_bytes(self.plain)
            initramfs.extract(initramfs.read_archive(self.plain), Path(directory) / "own")
            self.assertEqual((Path(directory) / "own/name").read_text(), "ferox")

    def test_damage(self):
        for name, data, code in (
                ("nothing", b"", "incomplete-archive"), ("padding", bytes(8), "incomplete-archive"),
                ("short header", self.plain[:50], "incomplete-archive"),
                ("text behind it", self.plain + b"text", "unknown-encoding"),
                ("cut zstd", fixture.zstd(self.plain)[:-9], "incomplete-archive"),
                ("cut gzip", gzip.compress(self.plain)[:-9], "incomplete-archive"),
                ("letters in a header", self.plain.replace(b"000041ed", b"0000-1ed", 1), "invalid-archive"),
                ("sign in a header", self.plain.replace(b"0000", b"+000", 1), "invalid-archive"),
                ("name that is no text", self.plain.replace(b"etc/name\0", b"etc/\xffame\0", 1), "invalid-archive"),
                ("overwritten entry", self.plain.replace(b"070701", b"070799", 2)[0:], "unknown-encoding"),
                ("entry twice", fixture.cpio(self.members * 2), "duplicate-member")):
            with self.subTest(name):
                self.assertEqual(self.refused(lambda data=data: initramfs.read_archive(data))[0][0], code)

    def test_extraction_stays_inside(self):
        for members in ([Member("a/../../b", 0o100644, 0, 0, 0, b"")],
                        [Member("out", 0o120777, 0, 0, 0, b"/etc"), Member("out/file", 0o100644, 0, 0, 0, b"")]):
            with self.subTest(members[-1].name), tempfile.TemporaryDirectory() as directory:
                archive = initramfs.Archive((("none", tuple(members)),))
                self.assertEqual(self.refused(lambda: initramfs.extract(archive, Path(directory)))[0][0], "invalid-archive")

    def test_compare(self):
        changed = [self.members[0], replace(self.members[1], mode=0o100644), *self.members[2:]]
        self.assertEqual([str(item) for item in initramfs.compare(self.members, changed)],
                         ["/etc~1name: different-member: mode 0600 became 0644 (etc/name)"])
        self.assertEqual([item.code for item in initramfs.compare(self.members, self.members[::-1])], ["different-order"])
        self.assertEqual(initramfs.compare(self.members, self.members), [])


class LookupTest(RefusalCase):
    def test_an_index_with_long_edges(self):
        """depmod joins nodes with one child into a prefix, which the fixture's writer does not."""
        data = bytes.fromhex("b007f457" "00020001" "c000000c") + b"sr_mod\0" + bytes.fromhex("00000001" "00000000") + b"path:\0"
        self.assertEqual(modules.read_index(data), {"sr_mod": ("path:",)})

    def test_an_unknown_index(self):
        self.assertEqual(self.refused(lambda: modules.read_index(bytes(12))), [("unknown-index", "/", None)])

    def test_device_names(self):
        aliases = {modules.canonical_alias("scsi:t-0x05*"): ("sr_mod",), "usb:v[0-9]*": ("other",)}
        self.assertEqual(modules.find_driver(aliases, "scsi:t-0x05"), ("sr_mod",))
        self.assertEqual(modules.canonical_alias("a-b[0-9]-c"), "a_b[0-9]_c")

    def test_a_damaged_module(self):
        self.assertEqual(self.refused(lambda: modules.read_module("x", "x.ko.zst", b"\x28\xb5\x2f\xfd")),
                         [("unreadable-module", "/x.ko.zst", "x")])


class CommandTest(unittest.TestCase):
    def test_transition(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            for name in fixture.INPUTS:
                shutil.copy(ROOT / name, work)
            lab = fixture.open_lab(work)
            paths = []
            for name in ("before", "after"):
                with tarfile.open(work / f"{name}.tar", "w") as archive:
                    for path, data in lab.files.items():
                        member = tarfile.TarInfo(path)
                        member.size = len(data)
                        archive.addfile(member, io.BytesIO(data))
                paths.append(work / f"{name}.pkg.tar.zst")
                paths[-1].write_bytes(fixture.zstd((work / f"{name}.tar").read_bytes()))
                lab.files[f"{lab.base}kernel/fs/isofs/isofs.ko.zst"] = fixture.zstd(fixture.module({"firmware": ["new.bin"]}))
            run = subprocess.run([sys.executable, "-B", CHECK, "transition", *paths], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(run.stdout), {
            "releases": ["7.3.8-arch1-1"] * 2, "added": [], "removed": [], "changed": ["isofs"],
            "dependencies": {"isofs": {"before": ["cdrom"], "after": []}}, "firmwareAdded": ["new.bin"], "firmwareRemoved": []})

    def test_compare(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("first", "second")]
            for path, mode in zip(paths, (0o100755, 0o100700), strict=True):
                path.write_bytes(fixture.cpio([Member("init", mode, 0, 0, 0, b"")]))
            run = subprocess.run([sys.executable, "-B", CHECK, "compare", *paths], capture_output=True, text=True, check=False)
            self.assertEqual((run.returncode, run.stderr),
                             (1, "ERROR: /init: different-member: mode 0755 became 0700 (init)\n"))
            run = subprocess.run([sys.executable, "-B", CHECK, "compare", paths[0], paths[0]], capture_output=True, text=True,
                                 check=True)
            self.assertTrue(json.loads(run.stdout)["identical"])


if __name__ == "__main__":
    unittest.main()
