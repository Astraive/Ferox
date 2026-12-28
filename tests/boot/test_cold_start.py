"""What a start may count as, on made-up runs, and the faults that firmware_boot_test.py makes in a copy. The guests are in that test."""
import json
import lzma
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "evidence")]

import attempts  # noqa: E402
import cold_start  # noqa: E402
import firmware_boot_test  # noqa: E402
import media_check  # noqa: E402

from ferox_image import boot_path  # noqa: E402  media_check has made it available

LIVE = "live-root 0a1b2c3d.1"
QUESTION = "printf 'FEROX-%s:%s\\n' '0123456789abcdef' \"$((12 * 34))\"\r"
CONSOLE = (("note", "checkpoint: firmware-route"), ("rx", "ISOLINUX 6.04\r\n"), ("rx", f"{LIVE} mounts: ready\r\n{LIVE} entry: attempt 1\r\n"),
           ("rx", f"{LIVE} medium: opened /dev/sr0\r\n"), ("rx", f"{LIVE} root: changes go to memory\r\n{LIVE} handover: to init\r\n"),
           ("rx", "Welcome to Ferox!\r\n"), ("rx", "ferox login: live (automatic login)\r\n[live@ferox ~]$ "), ("tx", QUESTION),
           ("rx", "\r\nFEROX-0123456789abcdef:408\r\n[live@ferox ~]$ "), ("end", "stopped by the test"))
STORE = {"before": "e" * 64, "template": "e" * 64}


def trace(rows) -> bytes:
    return b"".join(json.dumps({"t": float(number), "session": "a", "console": "ttyS0", "direction": kind, "content": text}).encode() + b"\n"
                    for number, (kind, text) in enumerate(rows, 1))


def run(number, rows=CONSOLE, **changes):
    return {"command": ["qemu", "-m", "2048"], "classification": attempts.classify(trace(rows)), "session": f"s{number}", "bootId": f"b{number}",
            "machineId": f"m{number}", "answer": f"a{number}", **changes}


def codes(found):
    return [item.code for item in found]


class ColdStartTest(unittest.TestCase):
    def test_two_cold_starts(self):
        self.assertEqual(cold_start.independent(run(1), run(2)), [])
        self.assertEqual(cold_start.independent(run(1, variables=STORE), run(2, variables=STORE)), [])

    def test_a_resumed_guest_is_no_second_start(self):
        shell = (("rx", "[live@ferox ~]$ "), ("tx", QUESTION), ("rx", "\r\nFEROX-0123456789abcdef:408\r\n"), ("end", "stopped by the test"))
        resumed = run(2, shell, command=["qemu", "-incoming", "exec:cat state"], bootId="b1", machineId="m1")
        found = cold_start.independent(run(1), resumed)
        self.assertEqual((codes(found), found[-1].path), (["resumed-guest", "no-cold-start", "same-state", "same-state"], "/machineId"))
        self.assertEqual(codes(cold_start.independent(run(1), run(1))), ["same-state"] * 4)

    def test_a_used_store_is_no_fresh_one(self):
        self.assertEqual(codes(cold_start.cold(run(1, variables={**STORE, "before": "f" * 64}))), ["used-variables"])

    def test_one_transport_is_no_evidence_for_the_other(self):
        def receipt(target, verdict="Pass", image="1" * 64):
            return {"criterionId": "X/shell", "subject": {"sha256": image}, "target": {"id": target}, "observation": {"verdict": verdict}}

        def verdicts(*receipts, firmware="bios"):
            return {name: row["verdict"] for name, row in cold_start.transports(receipts, "1" * 64, firmware).items()}
        disc, drive = receipt("x86_64-qemu-bios-kvm-optical"), receipt("x86-64-qemu-bios-kvm-usb")
        self.assertEqual(verdicts(disc), {"optical": "Pass", "removable": "Not run"})
        self.assertEqual(verdicts(disc, drive), {"optical": "Pass", "removable": "Pass"})
        self.assertEqual(verdicts(disc, drive, firmware="uefi"), {"optical": "Not run", "removable": "Not run"})
        self.assertEqual(verdicts(receipt("x86-64-qemu-bios-kvm-usb", image="2" * 64), receipt("x86-64-qemu-bios-kvm-optical", "Fail")),
                         {"optical": "Fail", "removable": "Not run"})

    def test_only_a_run_with_secure_boot_may_speak_of_signatures(self):
        receipt = {"criterionId": "OSB-275/fresh-answer"}
        for state in (0, None):
            scope = cold_start.uefi_scope({}, state, 1)
            self.assertEqual(codes(cold_start.claim(scope, receipt, "Secure Boot verified")), ["unsupported-claim"])
            self.assertEqual(cold_start.claim(scope, receipt, "ordinary UEFI start"), [])
        self.assertIn("no included target", cold_start.claim(cold_start.uefi_scope({}, 1, 0), receipt, "a signed chain")[0].message)

    def test_a_transcript_is_cut_after_a_line(self):
        whole = trace(CONSOLE)
        for last, stage in (("ISOLINUX", "loader"), ("medium: opened", "live-medium"), ("(automatic login)", "target-init")):
            with self.subTest(last):
                found = attempts.classify(cold_start.until(whole, last))
                self.assertEqual((found["outcome"], found["lastConfirmed"]), ("unverified", stage))
        with self.assertRaises(ValueError):
            cold_start.until(whole, "never")

    def test_stages_have_to_be_in_order(self):
        self.assertTrue(cold_start.in_order([1.0, 1.0, 2.5]))
        self.assertFalse(cold_start.in_order([1.0, 3.0, 2.5]))
        self.assertFalse(cold_start.in_order([1.0, None, 2.5]))

    def test_the_words_of_an_entry_are_replaced_in_place(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "copy")
            path.write_bytes(b"x" * 5000 + b"INITRD /a" + b"y" * 5000 + b"INITRD /a")
            self.assertEqual(firmware_boot_test.replaced(path, b"INITRD /a", b"#NITRD /a"), 2)
            self.assertEqual((path.stat().st_size, path.read_bytes().count(b"#NITRD /a")), (10018, 2))

    def test_each_fault_takes_away_one_thing(self):
        whole = lzma.decompress((HERE.parent / "evidence/fixtures/vm-lab/small.iso.xz").read_bytes())
        with tempfile.TemporaryDirectory() as directory:
            for name, change, stops in (("bios", firmware_boot_test.without_bios_entry, "bios-catalog"), ("uefi", firmware_boot_test.without_loader, "efi-image"),
                                        ("bios", firmware_boot_test.without_archive("bios"), None), ("uefi", firmware_boot_test.without_archive("uefi"), None)):
                path = Path(directory, "copy.iso")
                path.write_bytes(whole)
                change(path)
                medium = boot_path.Medium.open(path)
                with self.subTest(change=change):
                    self.assertEqual(media_check.check(path)["stopsAt"], stops)
                    self.assertEqual(path.stat().st_size, len(whole))
                    if stops is None:
                        entry = boot_path.ROUTES[name](medium, media_check.planned()[name])[1][0]
                        self.assertEqual([place for place in entry.initramfs if place], [])


if __name__ == "__main__":
    unittest.main()
