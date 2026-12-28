"""Stage deadlines, verdicts and receipts of the boot test, without booting anything."""

from argparse import Namespace
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import boot_test
from boot_test import DEAD_END, USERSPACE, DeadEnd, Observation, judge_guest, os_release_id
from serial_vm import SerialTimeout

VALIDATOR = boot_test.ROOT / "scripts" / "validate-verification-receipt.py"


class ScriptedVM:
    """A console whose lines appear at given seconds of a clock that only waiting advances."""

    firmware = "bios"

    def __init__(self, lines, firmware_log="Booting from DVD/CD..."):
        self.lines = lines
        self.now = 0
        self.log = firmware_log

    def elapsed(self):
        return self.now

    def firmware_log(self):
        return self.log

    def tail(self):
        return "last output"

    def note(self, _content):
        pass

    def observed_at(self, match):
        return next(when for when, text in self.lines if text == match.string)

    def expect(self, pattern, timeout, consume=True):
        deadline = self.now + timeout
        for when, text in self.lines:
            match = re.search(pattern, text)
            if match and when < deadline:
                self.now = max(self.now, when)
                return match
        self.now = deadline
        raise SerialTimeout("nothing")


BUDGETS = {"live-userspace": 40, "shell-prompt": 30, "total": 60}


@contextlib.contextmanager
def silent():
    with contextlib.redirect_stdout(io.StringIO()):
        yield


class DeadlineTests(unittest.TestCase):
    def wait(self, lines, *stages, **options):
        run = Observation(ScriptedVM(lines, **options), BUDGETS)
        try:
            with silent():
                for stage, pattern in stages:
                    run.wait(stage, pattern)
        except (SerialTimeout, DeadEnd) as error:
            return run, run.missed(error)
        return run, None

    def test_stage_cutoff_counts_from_the_last_checkpoint(self):
        run, missed = self.wait([(20, "Welcome to X!"), (49, "$ ")], ("live-userspace", USERSPACE), ("shell-prompt", r"\$ "))
        self.assertIsNone(missed)
        self.assertEqual([c["seconds"] for c in run.checkpoints], [20, 49])
        run, missed = self.wait([(20, "Welcome to X!"), (50, "$ ")], ("live-userspace", USERSPACE), ("shell-prompt", r"\$ "))
        self.assertIn("shell-prompt not reached (stopped at 50 s, stage cutoff 50 s, last checkpoint live-userspace", missed)

    def test_total_cutoff_is_not_moved_by_progress(self):
        _, missed = self.wait([(39, "Welcome to X!"), (60, "$ ")], ("live-userspace", USERSPACE), ("shell-prompt", r"\$ "))
        self.assertIn("total cutoff 60 s", missed)

    def test_dead_ends_stop_early(self):
        run, missed = self.wait([(5, "[    5.0] Kernel panic - not syncing: no init")], ("live-userspace", USERSPACE))
        self.assertIn("not syncing: no init", missed)
        self.assertLess(run.vm.now, 10)
        run, missed = self.wait([], ("live-userspace", USERSPACE), firmware_log="No bootable device.")
        self.assertIn("SeaBIOS: No bootable device", missed)
        self.assertLess(run.vm.now, 10)


class PatternTests(unittest.TestCase):
    def test_userspace_greeting(self):
        for text in ("Welcome to Ferox Linux (prototype)!", "ferox login: "):
            self.assertRegex(text, USERSPACE)
        for text in ("Welcome to GRUB!", "Welcome to Ferox Linux (initramfs)!", "Loading initial ramdisk ..."):
            self.assertNotRegex(text, USERSPACE)

    def test_dead_ends(self):
        for text in ('BdsDxe: failed to load Boot0001 "UEFI QEMU DVD-ROM QM00001 "', "grub rescue> ",
                     "You are in emergency mode. After logging in", "   Falling back to interactive prompt"):
            self.assertRegex(text, DEAD_END)
        self.assertNotRegex('BdsDxe: loading Boot0001 "UEFI QEMU DVD-ROM"', DEAD_END)


class JudgementTests(unittest.TestCase):
    @staticmethod
    def facts(release, firmware="bios"):
        return {"osRelease": {"status": 0, "output": release}, "firmware": {"status": 0, "output": firmware},
                "failedUnits": {"status": 0, "output": ""}, "screen": {"status": 0, "output": "[live@ferox ~]$"},
                "links": {"status": 0, "output": "lo  UNKNOWN  00:00:00:00:00:00 <LOOPBACK,UP,LOWER_UP>"},
                "defaultTarget": {"status": 0, "output": "multi-user.target"},
                "choices": {"status": 0, "output": ""}}

    def test_image_must_call_itself_ferox(self):
        self.assertIsNone(judge_guest(self.facts('NAME="Ferox"\nID=ferox\nID_LIKE=arch'), "bios", "image"))
        for release in ("ID=arch", "ID_LIKE=ferox", "ID=ferox2", "", 'NAME="ID=ferox"'):
            with self.subTest(release):
                self.assertIn("not 'ferox'", judge_guest(self.facts(release), "bios", "image"))
        self.assertIn("not 'ferox'", judge_guest({"osRelease": None}, "bios", "image"))
        self.assertIsNone(judge_guest(self.facts("ID=fixture"), "bios", "fixture"))

    def test_quoted_id(self):
        self.assertEqual(os_release_id(self.facts('ID="ferox"')), "ferox")

    def test_an_image_with_failed_units_is_not_a_pass(self):
        facts = self.facts("ID=ferox") | {"failedUnits": {"status": 0, "output": "a.service loaded failed failed A thing"}}
        self.assertEqual(judge_guest(facts, "bios", "image"), "units failed: a.service")
        self.assertIsNone(judge_guest(facts, "bios", "fixture"))
        for unanswered in (None, {"status": 1, "output": ""}):
            self.assertIn("did not say", judge_guest(facts | {"failedUnits": unanswered}, "bios", "image"))

    def test_a_blank_screen_is_not_a_pass(self):
        for screen in (None, {"status": 0, "output": "Starting"}):
            self.assertIn("screen", judge_guest(self.facts("ID=ferox") | {"screen": screen}, "bios", "image"))

    def test_a_network_card_or_no_answer_is_not_a_pass(self):
        for links in (None, {"status": 0, "output": "lo UNKNOWN\nenp0s2 UP"}):
            self.assertIn("no network card", judge_guest(self.facts("ID=ferox") | {"links": links}, "bios", "image"))

    def test_a_desktop_or_a_profile_is_not_a_pass(self):
        for output in ("/var/lib/ferox/profiles", "/usr/share/xsessions/a.desktop"):
            choices = {"status": 0, "output": output}
            self.assertIn("a desktop or a profile", judge_guest(self.facts("ID=ferox") | {"choices": choices}, "bios", "image"))
        for output in ("", "graphical.target"):
            target = {"status": 0, "output": output}
            self.assertIn("a desktop or a profile", judge_guest(self.facts("ID=ferox") | {"defaultTarget": target}, "bios", "image"))

    def test_guest_must_agree_about_the_firmware(self):
        self.assertIn("not uefi", judge_guest(self.facts("ID=ferox", "bios"), "uefi", "image"))


class FactTransportTests(unittest.TestCase):
    class VM:
        """Script the same status/stdout pair the serial marker returns."""
        def __init__(self, replies):
            self.replies = {boot_test.GUEST_FACTS[name]: (reply["status"], reply["output"])
                            for name, reply in replies.items() if name in boot_test.GUEST_FACTS}

        def elapsed(self):
            return 0

        def send(self, _text):
            pass

        def run(self, command, _prompt, _timeout):
            if command in self.replies:
                return self.replies[command]
            if command == "sudo -n dmesg -n 1 || dmesg -n 1":
                return 0, ""
            raise SerialTimeout("no answer")

    def verdict(self, facts, firmware="bios", kind="image"):
        observed = boot_test.collect_guest_facts(self.VM(facts), r"\$ ", 600)
        return judge_guest(observed, firmware, kind)

    def test_valid_looking_output_from_failed_observation_is_not_a_pass(self):
        facts = JudgementTests.facts("ID=ferox")
        for name in ("osRelease", "screen", "links", "firmware", "choices"):
            failed = facts[name] | {"status": 7}
            with self.subTest(name=name):
                self.assertIsNotNone(self.verdict(facts | {name: failed}))

    def test_firmware_needs_known_successful_observation_even_for_fixture(self):
        for kind in ("image", "fixture"):
            facts = JudgementTests.facts("ID=ferox", "uefi")
            self.assertIsNone(self.verdict(facts, firmware="uefi", kind=kind))
            for answer in (None, {"status": 1, "output": "uefi"},
                           {"status": 0, "output": ""}, {"status": 0, "output": "unknown"},
                           {"status": 0, "output": "uefi\nbios"}):
                with self.subTest(kind=kind, answer=answer):
                    changed = facts.copy()
                    if answer is None:
                        del changed["firmware"]
                    else:
                        changed["firmware"] = answer
                    self.assertIsNotNone(self.verdict(changed, firmware="uefi", kind=kind))

    def test_default_target_and_optional_paths_require_separate_observations(self):
        facts = JudgementTests.facts("ID=ferox")
        self.assertIsNone(self.verdict(facts))
        for name, answer in (("defaultTarget", None), ("defaultTarget", {"status": 1, "output": "multi-user.target"}),
                             ("choices", None), ("choices", {"status": 2, "output": ""})):
            with self.subTest(name=name, answer=answer):
                changed = facts.copy()
                if answer is None:
                    changed.pop(name, None)
                else:
                    changed[name] = answer
                self.assertIsNotNone(self.verdict(changed))


class FactCommandTests(unittest.TestCase):
    """Execute only the actual fact commands against a private synthetic tree."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for directory in ("etc", "var/lib", "usr/share", "sys/firmware"):
            (self.root / directory).mkdir(parents=True)

    def run_fact(self, name, prefix=""):
        command = boot_test.GUEST_FACTS[name]
        # All absolute filesystem paths in the tested commands point at fixtures.
        for path in ("/dev/vcs1", "/sys", "/etc", "/var", "/usr"):
            command = command.replace(path, shlex.quote(str(self.root)) + path)
        result = subprocess.run(["bash", "--noprofile", "--norc", "-c", prefix + command],
                                capture_output=True, text=True, check=False)
        return result.returncode, result.stdout.strip()

    def test_screen_pipeline_cannot_hide_failed_read_with_prompt(self):
        valid = "sudo() { printf '[live@ferox ~]$'; return 0; }; "
        failed = "sudo() { printf '[live@ferox ~]$'; return 7; }; "
        self.assertEqual(self.run_fact("screen", valid), (0, "[live@ferox ~]$"))
        status, output = self.run_fact("screen", failed)
        self.assertNotEqual(status, 0)
        self.assertEqual(output, "[live@ferox ~]$")

    def test_firmware_requires_observable_parent(self):
        self.assertEqual(self.run_fact("firmware"), (0, "bios"))
        (self.root / "sys/firmware/efi").mkdir()
        self.assertEqual(self.run_fact("firmware"), (0, "uefi"))
        (self.root / "sys/firmware/efi").rmdir()
        (self.root / "sys/firmware/efi").touch()
        self.assertNotEqual(self.run_fact("firmware")[0], 0)
        (self.root / "sys/firmware/efi").unlink()
        (self.root / "sys/firmware").rmdir()
        status, _ = self.run_fact("firmware")
        self.assertNotEqual(status, 0)

    def test_optional_choices_are_observed_without_systemd(self):
        systemctl = "systemctl() { printf 'multi-user.target\\n'; return 7; }; "
        self.assertEqual(self.run_fact("choices", systemctl), (0, ""))
        (self.root / "etc/ferox").mkdir()
        (self.root / "etc/ferox/profile-local").touch()
        (self.root / "usr/share/xsessions").mkdir()
        (self.root / "usr/share/xsessions/session.desktop").touch()
        status, output = self.run_fact("choices", systemctl)
        self.assertEqual(status, 0)
        self.assertEqual(set(output.splitlines()), {
            str(self.root / "etc/ferox/profile-local"),
            str(self.root / "usr/share/xsessions/session.desktop"),
        })

    def test_optional_choices_refuse_unobservable_places(self):
        (self.root / "usr/share/xsessions").symlink_to("missing")
        stub = "systemctl() { printf 'multi-user.target\\n'; return 0; }; "
        self.assertNotEqual(self.run_fact("choices", stub)[0], 0)
        (self.root / "usr/share/xsessions").unlink()
        # Even if there are no entries, a failed enumeration is not a successful empty list.
        self.assertNotEqual(self.run_fact("choices", stub + "ls() { return 1; }; ")[0], 0)
        (self.root / "etc/ferox").mkdir()
        self.assertNotEqual(self.run_fact("choices", stub + "find() { return 1; }; ")[0], 0)
        (self.root / "usr/share").rmdir()
        self.assertNotEqual(self.run_fact("choices", stub)[0], 0)


class ReceiptTests(unittest.TestCase):
    def receipt(self, verdict, reason=None, kind="image", accel="kvm", sha="a" * 64, challenge=True):
        record = {"subjectSha256": sha, "transcriptSha256": "b" * 64}
        if challenge:
            record |= {"challenge": {"promptSeconds": 1, "answeredSeconds": 2, "attempts": 1},
                       "guest": {"osRelease": {"status": 0, "output": "ID=ferox"},
                                 "systemState": {"status": 1, "output": "degraded"},
                                 "failedUnits": {"status": 0, "output": "a.service loaded failed failed A thing"}}}
        args = Namespace(iso=Path("x.iso"), subject=Path("x.iso"), subject_kind=kind, accel=accel,
                         firmware="bios", memory=2048)
        return boot_test.build_receipt(args, record, {}, verdict, reason, "c" * 40, True)

    def test_result_reports_the_system_state(self):
        result = self.receipt("Pass")["observation"]["result"]
        self.assertIn("os-release ID: ferox. systemd state: degraded. Failed units: a.service.", result)

    def test_fixture_never_claims_a_ferox_row(self):
        self.assertEqual(self.receipt("Pass")["criterionId"], "BOOT-KVM/serial")
        fixture = self.receipt("Pass", kind="fixture", accel="tcg")
        self.assertEqual(fixture["criterionId"], "FIXTURE-BOOT-BIOS-TCG/serial")
        self.assertTrue(any("not Ferox" in text for text in fixture["observation"]["limitations"]))

    @unittest.skipUnless(importlib.util.find_spec("jsonschema"), "needs tests/verification/requirements.txt")
    def test_every_verdict_validates(self):
        for receipt in (self.receipt("Pass"), self.receipt("Pass", kind="fixture"),
                        self.receipt("Fail", "no prompt", challenge=False), self.receipt("Fail", "wrong ID"),
                        self.receipt("Not run", "no /dev/kvm", challenge=False, sha=None)):
            result = subprocess.run([sys.executable, str(VALIDATOR), "-"], input=json.dumps(receipt),
                                    text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)


class CommandLineTests(unittest.TestCase):
    def run_with(self, directory, *options):
        with silent(), mock.patch.object(boot_test.signal, "signal"):
            status = boot_test.main([
                "--iso", f"{directory}/small.iso", "--firmware", "bios", "--accel", "tcg", "--out", f"{directory}/out", *options
            ])
        return status, json.loads((Path(directory) / "out/receipt.json").read_text())

    def test_an_iso_of_another_build_never_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "small.iso").write_bytes(b"one")
            built = {
                "kind": "ferox-image-build", "image": {"sha256": "0" * 64}, "build": {"id": "7"},
                "source": {"revision": "f" * 40}
            }
            Path(directory, "build-receipt.json").write_text(json.dumps(built))
            with mock.patch.object(boot_test, "SerialVM") as machine:
                status, receipt = self.run_with(directory, "--build-receipt", f"{directory}/build-receipt.json")
            machine.assert_not_called()
            self.assertEqual((status, receipt["observation"]["verdict"]), (2, "Not run"))
            self.assertIn(f"build-receipt.json is about {'0' * 64}", receipt["observation"]["rationale"])

    def test_a_console_that_ends_in_the_middle_fails_without_paths_of_the_host(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "small.iso").write_bytes(b"one")
            with mock.patch.object(boot_test, "SerialVM") as machine:
                vm = machine.return_value
                vm.identity, vm.session, vm.firmware, vm.lifecycle, vm.lost = {}, "a session", "bios", [], None
                vm.__enter__.return_value, vm.__exit__.return_value = vm, False
                vm.elapsed.return_value, vm.firmware_log.return_value = 1, "Booting from DVD/CD..."
                vm.expect.side_effect = boot_test.SerialClosed(f"QEMU ended; its log is {directory}/out/qemu.log")
                status, receipt = self.run_with(directory)
            self.assertEqual((status, receipt["observation"]["verdict"]), (1, "Fail"))
            self.assertIn("live-userspace not reached", receipt["observation"]["rationale"])
            self.assertIn(".../qemu.log", receipt["observation"]["rationale"])
            self.assertNotIn(directory, json.dumps(receipt))

    def test_missing_medium_is_not_run_and_replaces_old_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "transcript.jsonl").write_text("from an earlier run")
            with silent(), mock.patch.object(boot_test.signal, "signal"):
                status = boot_test.main(["--iso", f"{directory}/absent.iso", "--firmware", "bios",
                                         "--accel", "tcg", "--out", directory])
            receipt = json.loads((Path(directory) / "receipt.json").read_text())
            self.assertEqual((status, receipt["observation"]["verdict"]), (2, "Not run"))
            self.assertFalse((Path(directory) / "transcript.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
