"""The boot diagnostic: its form, the words of loaders, and the guide whose commands the guest test types."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "evidence")]

import boot_diagnostic  # noqa: E402
import live_system_test  # noqa: E402

ARTIFACT = {"name": "ferox.iso", "sha256": "0" * 64}


def trace(*lines: str, end: str = "stopped by the test") -> bytes:
    rows = [("note", "checkpoint: firmware-route"), *(("rx", f"{line}\r\n") for line in lines), ("end", end)]
    return b"".join(json.dumps({"t": float(number), "session": "a", "console": "ttyS0", "direction": kind, "content": text}).encode() + b"\n"
                    for number, (kind, text) in enumerate(rows, 1))


def read(data, private=(), **known):
    return boot_diagnostic.diagnose(data, artifact=ARTIFACT, target="synthetic", source="a" * 40, private=private, **known)


class BootDiagnosticTest(unittest.TestCase):
    def valid(self, record):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "record.json")
            path.write_text(json.dumps(record))
            return boot_diagnostic.check([path]) == 0

    def test_every_kind_has_the_form_of_the_schema(self):
        live, early = "live-root 0a1b2c3d.1", ("ISOLINUX 6.04  Copyright", "[    0.000000] Linux version 0.0.0", "[    0.512000] Run /init as init process")
        medium = (*early, f"{live} medium: opened /dev/sr0", f"{live} root: changes go to memory", f"{live} handover: to /sbin/init")
        for kind, record in {
                "not-started": read(None, prelaunch={"cause": "infrastructure", "reason": "no firmware"}),
                "firmware-failed": read(trace("BdsDxe: failed to load Boot0001: Not Found").replace(b"checkpoint: firmware-route", b"nothing")),
                "loader-failed": read(trace(early[0], "Could not find kernel image: linux")),
                "kernel-failed": read(trace(*early[:2], "[    0.6] Kernel panic - not syncing: VFS: Unable to mount root fs")),
                "early-mount-failed": read(trace(*early, f"{live} STOP at mounts: missing-console: no such device")),
                "root-selection-failed": read(trace(*medium[:4], f"{live} STOP at contents: wrong-payload: changed")),
                "target-init-failed": read(trace(*medium, "[    3.0] Kernel panic - not syncing: Attempted to kill init!")),
                "stage-timeout": read(trace(*medium[:4])), "console-timeout": read(trace(*medium, "Welcome to Ferox!")),
                "observation-lost": read(trace(*medium), interrupted="stopped by the operator")}.items():
            with self.subTest(kind):
                self.assertEqual(record["classification"], kind)
                self.assertTrue(self.valid(record), record)
        self.assertFalse(self.valid({**record, "classification": "hung"}))
        self.assertFalse(self.valid({**record, "failure": {"stage": "loader", "text": "made up"}}))

    def test_the_words_of_each_loader(self):
        for line in ("Could not find kernel image: /ferox/boot/x86_64/vmlinuz-linux", "Loading /ferox/boot/initramfs-linux.img... failed: No such file or directory",
                     "error: file `/boot/vmlinuz' not found.", r"Error loading \EFI\ferox\vmlinuz: Not Found", "EFI stub: ERROR: Failed to load initrd: 0x800000000000000e"):
            with self.subTest(line):
                record = read(trace("ISOLINUX 6.04", line))
                self.assertEqual((record["classification"], record["failure"]["stage"], record["nextStage"]), ("loader-failed", "loader", "kernel"))

    def test_a_long_console_stays_short(self):
        record = read(trace("ISOLINUX 6.04", *("x" * 1000 for _ in range(500))))
        self.assertLessEqual(len(json.dumps(record)), 4096)
        self.assertTrue(self.valid(record))

    def test_private_values_do_not_reach_the_words_of_the_record(self):
        record = read(trace("ISOLINUX 6.04", "Could not find kernel image: linux on loader"), private=("loader", "guest"))
        self.assertEqual((record["classification"], record["cause"], record["lastVerifiedStage"]), ("loader-failed", "guest", "loader"))
        self.assertEqual(record["excerpt"][-1]["text"], "Could not find kernel image: linux on <private>")
        said = read(trace("url https://me:hunter2@example.invalid api_key=abc serial number: 12345"))["excerpt"][-1]["text"]
        self.assertEqual(said, "url https://<secret>@example.invalid api_key=<secret> serial number: <private>")

    def test_the_guide_and_the_guest_test_have_the_same_commands(self):
        self.assertEqual(live_system_test.guide(), list(live_system_test.CHECKS))


if __name__ == "__main__":
    unittest.main()
