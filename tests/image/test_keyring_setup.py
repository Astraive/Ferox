"""Keyring setup failure boundaries, with no executable GPG or network calls."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.acquire import Store, objects_of  # noqa: E402
from ferox_image.admit import admit, publish  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402
from ferox_image.lock import decode  # noqa: E402
from ferox_image.verify import Keyring  # noqa: E402

FIXTURE = ROOT / "tests/evidence/fixtures/input-mirror"


class KeyringSetupTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lock = decode((FIXTURE / "inputs.lock.json").read_bytes())
        self.store, self.output = Store(self.directory / "store"), self.directory / "inputs"
        for item in objects_of(self.lock):
            data = (FIXTURE / unquote(urlsplit(item.locator).path).lstrip("/")).read_bytes()
            if item.digest:
                self.assertEqual(sha256(data), item.digest)
            self.store.path(item).write_bytes(data)
            if any(user == "build:core/archlinux-keyring" for user in item.users):
                self.ring = Keyring(self.store.path(item))
        self.assertEqual(len(self.ring.trusted), 3)
        self.setup_arguments = [
            ("--import",),
            ("--passphrase", "", "--quick-gen-key", "ferox-local", "ed25519", "cert", "never"),
            *(("--yes", "--local-user", "ferox-local", "--quick-lsign-key", key) for key in self.ring.trusted),
            ("--import-ownertrust",),
            ("--check-trustdb",),
        ]

    def fake(self, fail=None, *, status=2, failure=b"[GNUPG:] FAILURE setup 1\n", spawn=False, cleanup_error=False):
        calls, homes = [], set()

        def run(command, **options):
            program, flag, home, *arguments = command
            self.assertEqual(flag, "--homedir")
            if home not in homes:
                homes.add(home)
                self.addCleanup(shutil.rmtree, home, ignore_errors=True)
            if program == "gpgconf":
                self.assertEqual(arguments, ["--kill", "all"])
                calls.append("cleanup")
                if cleanup_error:
                    raise OSError("private cleanup path")
                return subprocess.CompletedProcess(command, 0)
            self.assertEqual(program, "gpg")
            prefix = ["--batch", "--no-auto-key-retrieve", "--status-fd", "1", "--pinentry-mode", "loopback"]
            self.assertEqual(arguments[:len(prefix)], prefix)
            action = tuple(arguments[len(prefix):])
            if action[0] == "--verify":
                calls.append("verify")
                # A simulated verifier has nothing valid to report.
                return subprocess.CompletedProcess(command, 1, stdout=b"", stderr=b"")
            self.assertEqual(action, self.setup_arguments[len(calls)])
            if action == ("--import",):
                self.assertEqual(options["input"], self.ring.keys)
            if action == ("--import-ownertrust",):
                self.assertEqual(options["input"], "".join(f"{key}:4:\n" for key in self.ring.trusted).encode())
            index = len(calls)
            calls.append(action)
            if index == fail:
                if spawn:
                    raise OSError("private executable path")
                return subprocess.CompletedProcess(command, status, stdout=failure,
                                                   stderr=b"private fixture path " * 200)
            return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

        return patch("ferox_image.verify.subprocess.run", side_effect=run), calls, homes

    def assert_setup_refusal(self, caught, step, calls, homes, expected):
        self.assertEqual([item.code for item in caught.exception.diagnostics], ["keyring-setup-failed"])
        diagnostic = caught.exception.diagnostics[0]
        self.assertEqual((diagnostic.code, diagnostic.path), ("keyring-setup-failed", "/verification/keyring"))
        self.assertIn(step, diagnostic.message)
        self.assertLess(len(diagnostic.message), 200)
        self.assertNotIn("private", diagnostic.message)
        self.assertEqual(calls, [*expected, "cleanup"])
        self.assertEqual(len(homes), 1)
        self.assertTrue(all(not Path(home).exists() for home in homes))
        self.assertFalse(self.output.exists())
        self.assertFalse(self.output.with_name("inputs.part").exists())

    def test_each_failed_setup_step_refuses_before_any_signed_input_or_publication(self):
        steps = ["import keys", "create local certification key", *["certify main key"] * 3,
                 "import ownertrust", "check trust database"]
        for index, step in enumerate(steps):
            with self.subTest(step=step, index=index):
                mocked, calls, homes = self.fake(index)
                with mocked, self.assertRaises(Refusal) as caught:
                    publish(admit(self.lock, self.store), self.store, self.output)
                self.assert_setup_refusal(caught, step, calls, homes, self.setup_arguments[:index + 1])
                self.assertIn("exit 2", caught.exception.diagnostics[0].message)

    def test_nonzero_exit_without_status_refuses(self):
        mocked, calls, homes = self.fake(0, failure=b"")
        with mocked, self.assertRaises(Refusal) as caught:
            with self.ring:
                self.fail("failed setup must not enter the context")
        self.assert_setup_refusal(caught, "import keys", calls, homes, self.setup_arguments[:1])
        self.assertIn("exit 2", caught.exception.diagnostics[0].message)

    def test_error_status_even_with_zero_exit_refuses(self):
        mocked, calls, homes = self.fake(1, status=0, failure=b"[GNUPG:] ERROR keygen 1\n")
        with mocked, self.assertRaises(Refusal) as caught:
            with self.ring:
                self.fail("failed setup must not enter the context")
        self.assert_setup_refusal(caught, "create local certification key", calls, homes, self.setup_arguments[:2])
        self.assertIn("ERROR", caught.exception.diagnostics[0].message)

    def test_unavailable_process_refuses_and_cleanup_error_does_not_hide_it(self):
        mocked, calls, homes = self.fake(1, spawn=True, cleanup_error=True)
        try:
            with mocked, self.assertRaises(Refusal) as caught:
                with self.ring:
                    self.fail("failed setup must not enter the context")
        except OSError:
            self.fail("missing GPG must produce a typed, sanitized refusal")
        self.assert_setup_refusal(caught, "create local certification key", calls, homes, self.setup_arguments[:2])

    def test_successful_setup_sequence_and_context_cleanup_are_unchanged(self):
        mocked, calls, homes = self.fake()
        with mocked:
            with self.ring as active:
                self.assertIs(active, self.ring)
                self.assertEqual(calls, self.setup_arguments)
                self.assertTrue(Path(active.home).is_dir())
        self.assertEqual(calls, [*self.setup_arguments, "cleanup"])
        self.assertTrue(all(not Path(home).exists() for home in homes))


if __name__ == "__main__":
    unittest.main()
