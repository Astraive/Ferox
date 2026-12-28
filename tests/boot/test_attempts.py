"""The launch plan, the classifier and the exported sample at their edges. The evidence package vm-lab has the ordinary cases."""
import json
import unittest

import attempts
import launch_plan


def trace(*rows, end="stopped by the test"):
    rows = [*rows, *([("end", end)] if end else [])]
    return b"".join(json.dumps({"t": number, "session": "a", "console": "c", "direction": kind, "content": text}).encode() + b"\n"
                    for number, (kind, text) in enumerate(rows, 1))


ROUTE = ("note", "checkpoint: firmware-route")


class ClassifyTests(unittest.TestCase):
    def test_a_loader_is_confirmed_by_the_kernel_that_it_started(self):
        found = attempts.classify(trace(ROUTE, ("rx", "[    0.000000] Linux version 1\r\n")))
        self.assertEqual((found["lastConfirmed"], found["nextUnknown"]), ("kernel", "early-userspace"))

    def test_a_quiet_kernel_is_confirmed_by_its_first_program(self):
        """The image's kernel shows only warnings, so an ordinary start has no line of it."""
        found = attempts.classify(trace(("rx", 'BdsDxe: starting Boot0001 "UEFI QEMU DVD-ROM"\r\n'), ("rx", "live-root 0a.1 entry: attempt 1\r\n")))
        self.assertEqual((found["lastConfirmed"], found["nextUnknown"]), ("early-userspace", "live-medium"))
        self.assertEqual({row["stage"]: row["by"] for row in found["stages"] if "by" in row}, {"loader": "kernel", "kernel": "early-userspace"})

    def test_a_panic_of_the_kernel_shows_that_it_ran(self):
        panic = "[    0.366048][    T1] Kernel panic - not syncing: VFS: Unable to mount root fs on unknown-block(0,0)\r\n"
        found = attempts.classify(trace(("rx", panic), ROUTE))
        self.assertEqual((found["lastConfirmed"], found["failure"]["stage"]), ("kernel", "early-userspace"))

    def test_another_boot_option_is_no_progress(self):
        found = attempts.classify(trace(("rx", 'BdsDxe: failed to load Boot0001 "DVD": Not Found\r\nBdsDxe: starting Boot0002 "Other"\r\n')))
        self.assertEqual((found["lastConfirmed"], found["failure"]["stage"]), ("launch", "firmware-route"))

    def test_firmware_that_finds_nothing_is_no_kernel_failure(self):
        found = attempts.classify(trace(ROUTE, ("note", f"{attempts.FIRMWARE}No bootable device.")))
        self.assertEqual((found["outcome"], found["failure"]["stage"]), ("guest-failed", "loader"))

    def test_a_trace_without_an_end_is_a_lost_capture(self):
        self.assertEqual(attempts.classify(trace(ROUTE, end=None))["cause"], "capture")

    def test_a_lost_capture_or_machine_is_no_failure_in_either_order(self):
        answered = (ROUTE, ("rx", "[live@ferox ~]$ "), ("tx", "printf 'FEROX-%s:%s\\n' '0123456789abcdef' \"$((12 * 34))\"\r"),
                    ("rx", "\r\nFEROX-0123456789abcdef:408\r\n"))
        for rows in ((ROUTE,), answered):
            for end, cause in (("capture lost while the guest was running", "capture"),
                               ("capture lost before the end of the guest: guest-shutdown", "capture"),
                               ("capture lost before the end of the guest: guest-reset", "capture"),
                               ("machine lost: QEMU ended with status -9, and neither the guest nor the test had asked for it", "infrastructure")):
                with self.subTest(rows=len(rows), end=end):
                    found = attempts.classify(trace(*rows, end=end))
                    self.assertEqual((found["outcome"], found["cause"], found["failure"]), ("unverified", cause, None))

    def test_a_panic_before_a_loss_still_counts(self):
        found = attempts.classify(trace(ROUTE, ("rx", "Kernel panic - not syncing: x\r\n"), end="machine lost: QEMU ended with status -9"))
        self.assertEqual(found["outcome"], "guest-failed")

    def test_a_stop_of_the_harness_does_not_hide_a_failure(self):
        found = attempts.classify(trace(ROUTE, ("rx", "Kernel panic - not syncing: x\r\n")), interrupted="stopped")
        self.assertEqual(found["outcome"], "guest-failed")


class ExportTests(unittest.TestCase):
    def test_a_computer_called_guest_takes_no_deciding_word(self):
        data = trace(ROUTE, ("rx", "Kernel panic - not syncing: asked by guest\r\n"))
        found, whole = attempts.export(data, private=["guest", "firmware-route"])["classification"], attempts.classify(data)
        self.assertEqual([found[name] for name in ("outcome", "cause", "lastConfirmed")], [whole[name] for name in ("outcome", "cause", "lastConfirmed")])
        self.assertEqual(found["stages"], whole["stages"])
        self.assertEqual(found["failure"]["text"], "Kernel panic - not syncing: asked by <private>")

    def test_short_names_only_match_whole_words(self):
        self.assertEqual(attempts.redacted("ada adapter /srv/ada", ["ada"])[0], "<private> adapter /srv/<private>")

    def test_the_live_user_is_no_person(self):
        self.assertEqual(attempts.redacted("/home/live/x /home/ada/x", ())[0], "/home/live/x <home>")

    def test_an_endless_line_is_cut(self):
        found = attempts.sample(trace(("rx", "Kernel panic - not syncing: " + "x" * 9000 + "\r\n")), budget={"first": 1, "last": 1, "bytes": 100})
        self.assertLessEqual(sum(len(row["text"]) for row in found["lines"]), 100)
        self.assertEqual(found["firstFailure"]["what"], "kernel-panic")


class InspectTests(unittest.TestCase):
    def test_a_bridge_hides_no_card(self):
        card = {"class_info": {"class": 0x0280}, "id": {"vendor": 1, "device": 2}}
        bridge = {"class_info": {"class": 0x0604}, "id": {"vendor": 1, "device": 1}, "pci_bridge": {"devices": [card]}}
        self.assertEqual(launch_plan.network_cards([{"devices": [bridge]}]), ["0001:0002"])

    def test_a_logged_disk_is_known_by_its_node(self):
        node = {"node-name": "disk0", "file": {"driver": "qcow2", "file": {"driver": "file", "filename": "/tmp/absent.qcow2"}}}
        for disks, wrong in ((["disk0"], []), ([], ["unknown-device"])):
            try:
                found = [] if launch_plan.inspect(["qemu", "-blockdev", json.dumps(node), "-nic", "none"], disks) else None
            except launch_plan.Refusal as refusal:
                found = [row.code for row in refusal.diagnostics]
            self.assertEqual(found, wrong)

    def test_commas_in_a_file_name(self):
        self.assertEqual(launch_plan.options("if=none,id=cd0,file=/a,,b"), {"if": "none", "id": "cd0", "file": "/a,b"})


if __name__ == "__main__":
    unittest.main()
