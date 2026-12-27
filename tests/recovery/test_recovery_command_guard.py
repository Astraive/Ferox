"""Synthetic serial transport tests of the actual recovery walkthrough helper.

No guest, shell, device or restore command is run.
"""
from pathlib import Path
import sys
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/installer"))

import vm_choices_test as walkthrough  # noqa: E402
from serial_vm import SerialTimeout  # noqa: E402


class FixtureConsole:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.sent = []

    def settle(self):
        pass

    def send(self, line):
        self.sent.append(line)

    def expect(self, pattern, timeout):
        if not self.responses:
            raise AssertionError("unexpected response request")
        return self.responses.pop(0)


PROMPT = (None, "preview text", "Anything else cancels: ", None)
RESTORE_PROMPT = (None, "To restore, type the name of the snapshot.\n", "Anything else cancels: ", None)
DELETE_PROMPT = (None, "Deleting cannot be undone. To delete, type the name.\n", "Anything else cancels: ", None)
FINISHED = (None, "result text", "", "0")
SHELL = (None,)


class RecoveryCommandGuardTest(unittest.TestCase):
    def test_unexpected_prompt_does_not_confirm_readonly_or_take(self):
        for line, words in (
                (walkthrough.LIST, {}),
                (walkthrough.SHOW, {"NAME": "good"}),
                (walkthrough.DISK_LIST, {"DISK": "fixture-disk"}),
                (walkthrough.DISK_SHOW, {"DISK": "fixture-disk", "NAME": "good"}),
                (walkthrough.TAKE, {"NAME": "good", "REASON": "fixture"})):
            with self.subTest(line=line):
                vm = FixtureConsole(PROMPT, FINISHED, SHELL)
                # The first command can be sent, but an unexpected confirmation
                # prompt must never be answered with any input.
                try:
                    walkthrough.run_text_command(vm, line, 1, **words)
                except Exception as error:
                    self.assertIsInstance(error, SerialTimeout)
                else:
                    self.fail("unexpected confirmation prompt was not refused")
                self.assertEqual(len(vm.sent), 1)
                self.assertNotIn("good\r", vm.sent)

    def test_explicit_mutation_confirms_only_the_exact_snapshot_name(self):
        for line, words in (
                (walkthrough.RESTORE, {"NAME": "good"}),
                (walkthrough.CHOOSE, {"DISK": "fixture-disk", "NAME": "good"}),
                (walkthrough.DELETE, {"NAME": "replaced-fixture"})):
            with self.subTest(line=line):
                prompt = DELETE_PROMPT if line == walkthrough.DELETE else RESTORE_PROMPT
                vm = FixtureConsole(prompt, FINISHED, SHELL)
                status, _ = walkthrough.run_text_command(vm, line, 1, confirm=True, **words)
                self.assertEqual(status, 0)
                self.assertEqual(len(vm.sent), 2)
                self.assertEqual(vm.sent[1], words["NAME"] + "\r")

    def test_mutation_without_confirmation_prompt_cannot_report_success(self):
        vm = FixtureConsole(FINISHED, SHELL)
        with self.assertRaises(SerialTimeout):
            walkthrough.run_text_command(vm, walkthrough.RESTORE, 1, confirm=True, NAME="good")
        self.assertEqual(len(vm.sent), 1)

    def test_wrong_mutation_prompt_never_confirms(self):
        vm = FixtureConsole(DELETE_PROMPT, FINISHED, SHELL)
        with self.assertRaises(SerialTimeout):
            walkthrough.run_text_command(vm, walkthrough.RESTORE, 1, confirm=True, NAME="good")
        self.assertEqual(len(vm.sent), 1)
        self.assertNotIn("good\r", vm.sent)

    def test_refused_mutation_without_prompt_still_reports_failure(self):
        vm = FixtureConsole((None, "refused", "", "1"), SHELL)
        self.assertEqual(walkthrough.run_text_command(vm, walkthrough.RESTORE, 1, confirm=True, NAME="good"),
                         (1, "refused"))
        self.assertEqual(len(vm.sent), 1)

    def test_confirmation_mode_must_match_the_exact_command(self):
        for line, confirm, words in (
                (walkthrough.SHOW, True, {"NAME": "good"}),
                (walkthrough.CHOOSE, False, {"DISK": "fixture-disk", "NAME": "good"}),
                ("sudo ferox-restore --confirm good --restore", True, {"NAME": "good"})):
            with self.subTest(line=line):
                vm = FixtureConsole(PROMPT, FINISHED, SHELL)
                with self.assertRaises(SerialTimeout):
                    walkthrough.run_text_command(vm, line, 1, confirm=confirm, **words)
                self.assertEqual(vm.sent, [])

    def test_mismatched_command_sequences_do_not_return_executable_mapping(self):
        def guide(commands):
            return "\n".join("    " + command for command in commands)

        commands = walkthrough.COMMANDS
        self.assertEqual(walkthrough.checked_text_commands(guide(commands)),
                         dict(zip(commands, commands)))
        for changed in (commands[:-1], (commands[1], commands[0], *commands[2:]),
                        (*commands, "sudo ferox-restore --snapshot bad --restore")):
            with self.subTest(changed=changed):
                with self.assertRaises(SerialTimeout):
                    walkthrough.checked_text_commands(guide(changed))


class RecoverySequenceGuardTest(unittest.TestCase):
    """Run the real scenario and serial command helper against fake transports.

    Host image creation, console startup, disk fingerprints and fixture shell
    actions are replaced entirely by in-memory witnesses.
    """

    uuid = "12345678-1234-1234-1234-123456789abc"
    node = "/dev/vda3"
    taken = "2026-12-24 06:31:39 it works"
    kept = "replaced-20261224-065039"
    guide = (ROOT / "image/profile/airootfs" / walkthrough.TEXT.lstrip("/")).read_text()
    steps = ("before", "take", "list", "show", "break", "off-before",
             "medium", "several", "disk-list", "disk-show", "choose",
             "off-medium", "after", "delete", "restore", "reboot", "last", "receipt", "cleanup")

    def scenario(self, fault=None):
        events = []
        root = self.node
        target_uuid = self.uuid
        selected = f"Ferox on {root}, file system {target_uuid}:"
        good = "  good                         2026-12-24 06:31:39  it works"
        list_text = f"{selected}\nIn use now: the current system.\n{good}"
        live_list = f"{selected}\nThis computer runs from another medium.\n{good}"
        preview = f"Snapshot:  good, on {root}\nTaken:     {self.taken}\n"
        shown = preview + "Preview only: nothing was changed. To restore: ferox-restore --snapshot good --restore"
        choose_output = f"Restored: good. The replaced system is {self.kept}.\nRestart now: what is written to / before that goes to the replaced system."
        status = lambda name, expected=0: (2 if fault == name else expected)
        rows = {
            "take": (status("take"), "Taken: good.", None),
            "list": (status("list"), list_text.replace(good, "") if fault == "missing-good" else list_text, None),
            "show": (status("show"), shown.replace(root, "/dev/vdb3") if fault == "wrong-initial-preview" else shown.replace("06:31:39", "06:31:40") if fault == "changed-initial-time" else shown, None),
            "several": (0 if fault == "several-status" else 1,
                        "There are several Ferox systems. Choose one with --disk:\n  /dev/vda  11 GiB  ferox-disk0\n  /dev/vdb  11 GiB  ferox-disk1\nferox-restore: no disk was chosen\nNothing was changed."
                        if fault != "several-message" else "another error", None),
            "disk-list": (status("disk-list"), live_list.replace(target_uuid, "ffffffff-ffff-ffff-ffff-ffffffffffff")
                          if fault == "wrong-root-list" else live_list.replace(good, good + ", NOT complete")
                          if fault == "incomplete-good" else live_list.replace("06:31:39", "06:31:40") if fault == "changed-live-list-time" else live_list, None),
            "disk-show": (status("disk-show"), shown.replace(root, "/dev/vdb3") if fault == "wrong-live-preview" else shown, None),
            "choose": (status("choose"), "not a completed restore" if fault == "missing-kept" else choose_output,
                       (preview.replace(root, "/dev/vdb3") if fault == "wrong-choose-prompt" else preview) + RESTORE_PROMPT[1]),
            "delete": (status("delete"), "no deletion receipt" if fault == "missing-delete" else f"Deleted: {self.kept}. Free space: 5 GiB",
                       f"  {self.kept if fault != 'wrong-delete-prompt' else 'replaced-other'}  2026-12-24 06:31:39 set aside by a restore\n" + DELETE_PROMPT[1]),
            "restore": (status("restore"), "no restore receipt" if fault == "missing-restore" else choose_output,
                        (preview.replace(root, "/dev/vdb3") if fault == "wrong-restore-prompt" else preview) + RESTORE_PROMPT[1]),
        }
        commands = {
            "take": walkthrough.TAKE.replace("NAME", "good").replace("REASON", "it works"),
            "list": walkthrough.LIST, "show": walkthrough.SHOW.replace("NAME", "good"),
            "several": walkthrough.LIST, "disk-list": walkthrough.DISK_LIST.replace("DISK", "/dev/vda"),
            "disk-show": walkthrough.DISK_SHOW.replace("DISK", "/dev/vda").replace("NAME", "good"),
            "choose": walkthrough.CHOOSE.replace("DISK", "/dev/vda").replace("NAME", "good"),
            "delete": walkthrough.DELETE.replace("NAME", self.kept), "restore": walkthrough.RESTORE.replace("NAME", "good"),
        }

        class Transport(FixtureConsole):
            def __init__(self, phase, names):
                self.phase, self.names = phase, iter(names)
                self.exit_reason = None
                super().__init__()

            def send(self, line):
                super().send(line)
                if line == walkthrough.REBOOT + "\r":
                    events.append("reboot")
                elif line == "poweroff\r":
                    events.append("off-" + self.phase)
                elif '; echo "ended with $?.' in line:
                    name = next(self.names)
                    events.append(name)
                    if line != f'{commands[name]}; echo "ended with $?."\r':
                        raise AssertionError(f"unexpected fixture command for {name}: {line!r}")
                    self.answer = (self_outer.kept if name == "delete" else "good") + "\r"
                    code, output, question = rows[name]
                    if question:
                        self.responses += [(None, question, "Anything else cancels: ", None),
                                           (None, output, "", str(code)), SHELL]
                    else:
                        self.responses += [(None, output, "", str(code)), SHELL]
                else:
                    if line != self.answer:
                        raise AssertionError(f"unexpected confirmation input: {line!r}")
                    events.append("answer-" + self.phase)

            def wait_exit(self, timeout):
                transition = {"before": "off-before", "medium": "off-medium", "after": "reboot"}[self.phase]
                expected = "guest-reset" if transition == "reboot" else "guest-shutdown"
                opposite = "guest-shutdown" if transition == "reboot" else "guest-reset"
                self.exit_reason = {transition + "-panic": "guest-panic", transition + "-opposite": opposite,
                                    transition + "-no-reason": None}.get(fault, expected)
                return 1 if fault == transition + "-status" else 0

        def open_phase(name):
            phase = {"text-before": "before", "text-medium": "medium",
                     "text-after": "after", "text-last": "last"}[name]
            events.append(phase)
            names = {"before": ("take", "list", "show"), "medium": ("several", "disk-list", "disk-show", "choose"),
                     "after": ("delete", "restore"), "last": ()}[phase]
            return nullcontext(Transport(phase, names))

        class FakeMachine:
            def __init__(self, cases, vm, *args):
                self.vm, self.cases, self.slow = vm, cases, cases.slow
                self.health = ({"root": "overlay", "state": "running"}
                               if fault in ("before-health", "after-health") and fault.startswith(vm.phase) else walkthrough.HEALTHY)

            # Preserve the actual output-only wrapper in case the walkthrough
            # mistakenly uses it for a read whose status is required.
            ask = walkthrough.Machine.ask

            def run(self, command, timeout=120):
                if command == f"cat {walkthrough.TEXT}":
                    name = self.vm.phase + "-guide-read"
                    events.append("read-" + name)
                    return (status(name), self_outer.guide +
                            ("\nChanged text\n" if fault == "changed-guide" and self.vm.phase == "medium" else ""))
                if command == "cat /etc/motd.d/*":
                    events.append("read-medium-greeting")
                    return status("medium-greeting-read"), walkthrough.TEXT
                if command == "findmnt -nro SOURCE,UUID,FSTYPE,FSROOT /":
                    value = ("ffffffff-ffff-ffff-ffff-ffffffffffff"
                             if fault == "after-root" and self.vm.phase == "after" else target_uuid)
                    return (1 if fault == "before-root-status" else 0,
                            f"{root}[/@] {value} btrfs /@")
                if command.startswith("lsblk -dnro NAME,SERIAL"):
                    listing = ("vda ferox-disk1\nvdb ferox-disk0"
                               if fault == "wrong-live-disks" and self.vm.phase == "medium"
                               else "vda ferox-disk0\nvdb ferox-disk1" if self.vm.phase == "medium" else "vda ferox-disk0")
                    return 0, listing
                raise AssertionError(f"unexpected fake observation: {command}")

            def do(self, command):
                if command != "rm /boot/vmlinuz-linux && sync -f /":
                    raise AssertionError(f"unexpected fake fixture command: {command}")
                events.append("break")

            # Use the actual legacy wrapper (which discarded process status).
            power_off = walkthrough.Machine.power_off

        class FakeInstaller(FakeMachine):
            ask = walkthrough.Installer.ask
            power_off = walkthrough.Installer.power_off

        self_outer = self
        disk = SimpleNamespace(unlink=lambda: events.append("cleanup"))
        def record(*args, **kwargs):
            events.append("receipt")
            if fault is None:
                self.assertEqual(kwargs["observed"].get("transitions"), [
                    {"command": "poweroff", "status": 0, "reason": "guest-shutdown"},
                    {"command": "poweroff", "status": 0, "reason": "guest-shutdown"},
                    {"command": walkthrough.REBOOT, "status": 0, "reason": "guest-reset"},
                ])
                for key, value in kwargs["require"].items():
                    self.assertEqual(kwargs["observed"][key], value, key)

        cases = SimpleNamespace(other="fixture-only", password="fixture", slow=1,
                                boot=lambda name, **kwargs: open_phase(name), case=record)
        fingerprints = iter(("baseline", "changed" if fault == "changed-other" else "baseline", "baseline"))
        with patch.multiple(walkthrough, copy_of=lambda *args: disk, fingerprint=lambda x: next(fingerprints),
                            installed=lambda cases, disk, name: open_phase(name), start=lambda cases, disk, name: open_phase(name),
                            Machine=FakeMachine, Installer=FakeInstaller, log_in=lambda *args: walkthrough.HEALTHY):
            error = None
            try:
                walkthrough.text(cases)
            except SerialTimeout as caught:
                error = caught
        return [event for event in events if not event.startswith(("answer-", "read-"))], events, error

    def test_each_failed_stage_stops_before_later_fixture_mutation(self):
        cases = {
            "before-health": "before", "before-root-status": "before",
            "take": "take", "list": "list", "missing-good": "list",
            "show": "show", "wrong-initial-preview": "show", "changed-initial-time": "show",
            "changed-guide": "medium", "wrong-live-disks": "medium",
            "several-status": "several", "several-message": "several",
            "disk-list": "disk-list", "wrong-root-list": "disk-list", "incomplete-good": "disk-list", "changed-live-list-time": "disk-list",
            "disk-show": "disk-show", "wrong-live-preview": "disk-show",
            "choose": "choose", "missing-kept": "choose", "wrong-choose-prompt": "choose",
            "changed-other": "off-medium", "after-health": "after", "after-root": "after",
            "delete": "delete", "missing-delete": "delete", "wrong-delete-prompt": "delete",
            "restore": "restore", "missing-restore": "restore", "wrong-restore-prompt": "restore",
        }
        for fault, stop in cases.items():
            with self.subTest(fault=fault):
                steps, events, error = self.scenario(fault)
                self.assertEqual(steps, list(self.steps[:self.steps.index(stop) + 1]))
                self.assertIsInstance(error, SerialTimeout)
                if fault == "wrong-choose-prompt":
                    self.assertNotIn("answer-medium", events)
                if fault == "wrong-delete-prompt":
                    self.assertNotIn("answer-after", events)
                if fault == "wrong-restore-prompt":
                    self.assertEqual(events.count("answer-after"), 1)

    def test_valid_output_from_failed_reads_cannot_authorize_later_mutations(self):
        # Only the exit status differs from the successful fixture. Every
        # read still supplies the exact expected text (including the MOTD).
        for fault, stop, reads in (
                ("before-guide-read", "before", ["read-before-guide-read"]),
                ("medium-guide-read", "medium", ["read-before-guide-read", "read-medium-guide-read"]),
                ("medium-greeting-read", "medium",
                 ["read-before-guide-read", "read-medium-guide-read", "read-medium-greeting"])):
            with self.subTest(fault=fault):
                steps, events, error = self.scenario(fault)
                self.assertEqual(steps, list(self.steps[:self.steps.index(stop) + 1]))
                self.assertIsInstance(error, SerialTimeout)
                self.assertEqual([event for event in events if event.startswith("read-")], reads)
                self.assertNotIn("answer-medium", events)

    def test_wrong_guest_exit_status_or_reason_stops_before_next_phase(self):
        for transition in ("off-before", "off-medium", "reboot"):
            for outcome in ("status", "panic", "opposite", "no-reason"):
                with self.subTest(transition=transition, outcome=outcome):
                    steps, events, error = self.scenario(transition + "-" + outcome)
                    self.assertEqual(steps, list(self.steps[:self.steps.index(transition) + 1]))
                    self.assertIsInstance(error, SerialTimeout)
                    self.assertNotIn("receipt", events)

    def test_successful_fixture_sequence_retains_expected_evidence(self):
        steps, events, error = self.scenario()
        self.assertIsNone(error)
        self.assertEqual(steps, list(self.steps))
        self.assertEqual(events.count("answer-medium"), 1)
        self.assertEqual(events.count("answer-after"), 2)


if __name__ == "__main__":
    unittest.main()
