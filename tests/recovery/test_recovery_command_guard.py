"""Synthetic serial transport tests of the actual recovery walkthrough helper.

No guest, shell, device or restore command is run.
"""
from pathlib import Path
import sys
import unittest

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


if __name__ == "__main__":
    unittest.main()
