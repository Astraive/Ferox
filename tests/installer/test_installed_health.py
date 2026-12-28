"""Inert checks of the installed-health observation, never a guest start."""
import contextlib
import io
import unittest
from unittest.mock import Mock

from vm_install_test import CheckFailed, InstallTest


STATE = "timeout 600 systemctl is-system-running --wait"
FAILED = "SYSTEMD_COLORS=0 systemctl list-units --failed --plain --no-legend --no-pager"
ROOT = "findmnt -no FSTYPE,UUID,FSROOT /"


class InstalledHealthTest(unittest.TestCase):
    def fixture(self, status=0, state="running", failed=(0, ""), root=(0, "btrfs fixture-id /@")):
        case = object.__new__(InstallTest)
        case.slow = 8
        case.phase = "installed-fixture"
        case.checks = []
        case.root_uuid = "fixture-id"
        vm = Mock()
        vm.run.side_effect = [(status, state), failed, root]
        return case, vm

    @staticmethod
    def commands(vm):
        return [call.args[0] for call in vm.run.call_args_list]

    @staticmethod
    def inspect(case, vm):
        with contextlib.redirect_stdout(io.StringIO()):
            case.inspect_health(vm)

    def test_nonzero_running_text_cannot_qualify_or_start_more_queries(self):
        # Nonzero infrastructure, intentionally non-running status and
        # timeout/kill exit results can all carry stale or misleading stdout.
        for status in (1, 3, 7, 124, 125, 126, 127, 137, False, 0.0, None):
            with self.subTest(status=status):
                case, vm = self.fixture(status=status)
                with self.assertRaises(CheckFailed) as rejected:
                    self.inspect(case, vm)
                self.assertEqual(self.commands(vm), [STATE])
                self.assertEqual(len(case.checks), 1)
                row = case.checks[0]
                self.assertEqual(row["name"], "no failed units")
                self.assertFalse(row["ok"])
                self.assertIn(f"status {status}", row["detail"])
                self.assertIn("running", row["detail"])
                self.assertIn(f"status {status}", str(rejected.exception))

    def test_successful_running_empty_failed_units_and_expected_root_preserved(self):
        case, vm = self.fixture()
        self.inspect(case, vm)
        self.assertEqual(self.commands(vm), [STATE, FAILED, ROOT])
        self.assertEqual(vm.run.call_args_list[0].kwargs["timeout"], 300 * case.slow)
        self.assertEqual([row["name"] for row in case.checks],
                         ["no failed units", "the root is the installed Btrfs subvolume"])
        self.assertEqual([row["ok"] for row in case.checks], [True, True])
        self.assertEqual(case.checks[0]["detail"], "running")
        self.assertEqual(case.checks[1]["detail"], "['btrfs', 'fixture-id', '/@']")

    def test_successful_status_does_not_replace_actual_running_state(self):
        for state in ("", "degraded", "starting", "maintenance", "running\nfailed"):
            with self.subTest(state=state):
                case, vm = self.fixture(state=state)
                with self.assertRaises(CheckFailed):
                    self.inspect(case, vm)
                self.assertEqual(self.commands(vm), [STATE, FAILED])
                self.assertFalse(case.checks[0]["ok"])

    def test_failed_units_output_still_fails_health(self):
        case, vm = self.fixture(failed=(0, "fixture.service loaded failed failed fixture"))
        with self.assertRaises(CheckFailed):
            self.inspect(case, vm)
        self.assertEqual(self.commands(vm), [STATE, FAILED])
        self.assertFalse(case.checks[0]["ok"])

    def test_list_units_nonzero_empty_text_preserves_status_failure(self):
        case, vm = self.fixture(failed=(4, ""))
        with self.assertRaisesRegex(CheckFailed, "status 4"):
            self.inspect(case, vm)
        self.assertEqual(self.commands(vm), [STATE, FAILED])
        self.assertEqual(case.checks, [])

    def test_wrong_root_and_failed_root_read_still_refuse(self):
        case, vm = self.fixture(root=(0, "btrfs other-id /@"))
        with self.assertRaises(CheckFailed):
            self.inspect(case, vm)
        self.assertEqual(self.commands(vm), [STATE, FAILED, ROOT])
        self.assertEqual([row["ok"] for row in case.checks], [True, False])
        case, vm = self.fixture(root=(7, "btrfs fixture-id /@"))
        with self.assertRaisesRegex(CheckFailed, "status 7"):
            self.inspect(case, vm)
        self.assertEqual(self.commands(vm), [STATE, FAILED, ROOT])
        self.assertEqual([row["ok"] for row in case.checks], [True])


if __name__ == "__main__":
    unittest.main()
