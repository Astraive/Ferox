"""What a running live system says about its layers and its image, on made-up reports. The guests are in tests/boot/live_*_test.py."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.candidate import check_running  # noqa: E402
from ferox_image.live_state import check_layers  # noqa: E402

BASE, CHANGES = "/run/archiso/airootfs", "/run/archiso/cowspace"
OVERLAY = f"airootfs / overlay rw,relatime,lowerdir={BASE},upperdir={CHANGES}/upperdir,workdir={CHANGES}/workdir 0 0\n"
SQUASHFS, TMPFS = f"/dev/loop0 {BASE} squashfs ro,relatime 0 0\n", f"cowspace {CHANGES} tmpfs rw,relatime,size=262144k 0 0\n"
RUN = "tmpfs /run tmpfs rw,nosuid,nodev 0 0\n"


class LayersTest(unittest.TestCase):
    def test_a_read_only_base_below_memory(self):
        layers, found = check_layers(OVERLAY + RUN + SQUASHFS + TMPFS)
        self.assertEqual(found, [])
        self.assertEqual({part: (row["place"], row["type"], row["writable"]) for part, row in layers.items()},
                         {"base": (BASE, "squashfs", False), "changes": (CHANGES, "tmpfs", True)})

    def test_reports_that_prove_nothing(self):
        for name, report, codes in (
                ("writable base", OVERLAY + RUN + SQUASHFS.replace(" ro,", " rw,") + TMPFS, ["wrong-layer"]),
                ("base is the writable layer", OVERLAY.replace(f"{CHANGES}/upperdir", f"{BASE}/upperdir") + RUN + SQUASHFS + TMPFS, ["wrong-layer"]),
                ("changes on a disk", OVERLAY + RUN + SQUASHFS + f"/dev/vda {CHANGES} ext4 rw 0 0\n", ["wrong-layer"]),
                ("two bases", OVERLAY.replace(BASE, f"{BASE}:/mnt") + RUN + SQUASHFS + TMPFS, ["ambiguous-layer"]),
                ("base covered", OVERLAY + RUN + SQUASHFS + f"none {BASE} tmpfs rw 0 0\n" + TMPFS, ["ambiguous-layer"]),
                ("layers not mounted", OVERLAY, ["ambiguous-layer"] * 2),
                ("no overlay", f"/dev/vda / ext4 rw 0 0\n{SQUASHFS}{TMPFS}", ["no-layers"]),
                ("covered root", OVERLAY + "none / tmpfs rw 0 0\n" + SQUASHFS + TMPFS, ["no-layers"]), ("empty", "", ["no-layers"])):
            with self.subTest(name):
                self.assertEqual([problem.code for problem in check_layers(report)[1]], codes)


class RunningCandidateTest(unittest.TestCase):
    THIS = {"kernel": "6.18.1.arch1-2", "image": "a" * 64, "root": "b" * 128, "release": "Ferox 0.1.0-alpha.1"}

    def test_the_release_text_decides_nothing(self):
        self.assertEqual(check_running(self.THIS, {**self.THIS, "release": "something else"}), [])
        for part in ("kernel", "image", "root"):
            with self.subTest(part):
                found = check_running({**self.THIS, part: "c"}, self.THIS)
                self.assertEqual([(problem.code, problem.path) for problem in found], [("other-candidate", f"/{part}")])
                self.assertEqual(len(check_running(self.THIS, {key: value for key, value in self.THIS.items() if key != part})), 1)


if __name__ == "__main__":
    unittest.main()
