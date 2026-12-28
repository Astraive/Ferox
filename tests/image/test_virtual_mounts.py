"""Which virtual mounts a live system has to have, on made-up reports. The guests are in tests/boot/live_system_test.py."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.virtual_mounts import check, decode  # noqa: E402

TEXT = (ROOT / "image/virtual-mounts.json").read_bytes()
POLICY = decode(TEXT)
STORAGE = {"/": "overlay", "/run/archiso/bootmnt": "iso9660", "/run/archiso/airootfs": "squashfs"}


def report(*rows: tuple[str, str]) -> str:
    return "".join(f"{number} 1 0:{number} / {place} rw,nosuid shared:1 - {kind} none rw\n" for number, (place, kind) in enumerate(rows, 20))


WHOLE = [*STORAGE.items(), *((place, entry["types"][0]) for place, entry in POLICY.mounts.items() if entry["essential"])]


class VirtualMountsTest(unittest.TestCase):
    def found(self, rows):
        seen, problems = check(POLICY, report(*rows))
        self.assertEqual(seen["usable"], not problems)
        return [(problem.code, problem.path) for problem in problems]

    def test_the_essential_set_is_enough(self):
        seen, problems = check(POLICY, report(*WHOLE))
        self.assertEqual((problems, seen["storage"]), ([], sorted(map(list, STORAGE.items()))))

    def test_each_essential_mount_is_missed(self):
        for place, entry in POLICY.mounts.items():
            if entry["essential"]:
                self.assertEqual(self.found([row for row in WHOLE if row[0] != place]), [("missing-mount", place)])

    def test_what_is_not_as_listed(self):
        for name, rows, wanted in (
                ("another virtual mount", [*WHOLE, ("/mnt", "tmpfs")], [("unexpected-mount", "/mnt")]),
                ("another type", [("/proc", "tmpfs") if row[0] == "/proc" else row for row in WHOLE], [("wrong-type", "/proc")]),
                ("a disk in its place", [("/run", "ext4") if row[0] == "/run" else row for row in WHOLE], [("missing-mount", "/run")]),
                ("covered by itself", [*WHOLE, ("/proc", "proc")], [("mounted-twice", "/proc")])):
            with self.subTest(name):
                self.assertEqual(self.found(rows), wanted)

    def test_storage_and_optional_mounts_are_no_finding(self):
        self.assertEqual(self.found([*WHOLE, ("/mnt", "ext4"), ("/run/credentials/a.service", "ramfs"), ("/proc/sys/fs/binfmt_misc", "autofs"),
                                     ("/proc/sys/fs/binfmt_misc", "binfmt_misc")]), [])

    def test_a_damaged_report_and_a_damaged_list(self):
        with self.assertRaises(Refusal):
            check(POLICY, "proc /proc proc rw 0 0\n")
        for change in (lambda mounts: mounts["/proc"].pop("types"), lambda mounts: mounts["/proc"].update(essential="yes"),
                       lambda mounts: mounts["/run/credentials/*"].update(essential=True), lambda mounts: mounts.update({"proc": mounts["/proc"]})):
            changed = json.loads(TEXT)
            change(changed["mounts"])
            with self.assertRaises(Refusal):
                decode(json.dumps(changed).encode())


if __name__ == "__main__":
    unittest.main()
