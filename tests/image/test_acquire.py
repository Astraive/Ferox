"""Tests of the acquisition that the evidence records do not show: odd servers, odd files and the command."""
from dataclasses import replace
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/evidence")]

from ferox_image.acquire import (  # noqa: E402
    Object, Policy, Reader, SecureRedirects, Sources, Store, acquire, objects_of)
from ferox_image.documents import Refusal, parse_json, sha256  # noqa: E402
from ferox_image.lock import decode  # noqa: E402
from mirror import Mirror  # noqa: E402

FIXTURE = ROOT / "tests/evidence/fixtures/input-mirror"
COMMAND = ROOT / "scripts/acquire-image-inputs.py"


class Case(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))


class TransferTest(Case):
    """One object of 1000 bytes, from a server that behaves in some way."""

    def setUp(self):
        super().setUp()
        self.data = bytes(range(250)) * 4
        (self.directory / "served").mkdir()
        (self.directory / "served/thing").write_bytes(self.data)
        self.mirror = self.enterContext(Mirror(self.directory / "served"))
        self.item = Object("package", ("image:core/thing",), sha256(self.data), "thing",
                           "https://archive.example.invalid/thing", "/packages/0", len(self.data))
        self.store = Store(self.directory / "store")

    def read(self, item: Object | None = None, **policy):
        policy = Policy(**{"pause": 0, "timeout": 5, **policy})
        result = Reader(self.store, Sources((self.mirror.address,)), policy, lambda line: None).read(item or self.item)
        if result.path:
            self.assertEqual(result.path.read_bytes(), self.data)
            self.assertEqual(list(self.store.partial.iterdir()), [])
        return [(attempt.outcome, attempt.resumed, attempt.discarded) for attempt in result.attempts]

    def test_only_transient_answers_are_asked_again(self):
        for status, outcomes in ((503, ["unreachable", "complete"]), (429, ["unreachable", "complete"]),
                                 (403, ["refused"]), (410, ["not-found"])):
            with self.subTest(status):
                self.store = Store(self.directory / str(status))
                self.mirror.faults = {"thing": [status]}
                self.assertEqual([outcome for outcome, _, _ in self.read()], outcomes)

    def test_a_weak_revision_is_not_resumed(self):
        self.mirror.weak, self.mirror.faults = "W/", {"thing": [("cut", 400)]}
        self.assertEqual(self.read(), [("interrupted", 0, 0), ("complete", 0, 400)])
        self.assertEqual([wanted for _, _, wanted in self.mirror.requests], [None, None])

    def test_changed_partial_bytes_are_not_trusted(self):
        self.mirror.faults = {"thing": [("cut", 400)]}
        self.read(attempts=1)
        part, = (path for path in self.store.partial.iterdir() if path.suffix != ".json")
        part.write_bytes(b"x" * 400)
        self.assertEqual(self.read(), [("content-mismatch", 400, 0), ("complete", 0, 0)])

    def test_a_partial_as_long_as_the_object_starts_again(self):
        self.mirror.faults = {"thing": [("cut", 400)]}
        self.read(attempts=1)
        part, = (path for path in self.store.partial.iterdir() if path.suffix != ".json")
        part.write_bytes(b"x" * 1000)
        self.assertEqual(self.read(), [("interrupted", 0, 1000), ("complete", 0, 0)])

    def test_another_length_is_refused_before_the_transfer(self):
        self.assertEqual(self.read(replace(self.item, size=999)), [("content-mismatch", 0, 0)])
        self.assertEqual(list(self.store.objects.iterdir()), [])

    def test_silence_and_slowness_end(self):
        for policy in ({"timeout": 0.2}, {"limit": -1}):
            with self.subTest(policy):
                self.store = Store(self.directory / str(policy))
                self.mirror.faults = {"thing": [("hold", 400)]}
                self.assertEqual(self.read(attempts=1, **policy), [("interrupted", 0, 0)])

    def test_a_malformed_reply_does_not_hide_a_good_source(self):
        for headers in ({"Content-Length": "abc"}, {"Location": "http://[::1/thing"}):
            with self.subTest(headers), Mirror(self.directory / "served") as good:
                self.store = Store(self.directory / next(iter(headers)))
                self.mirror.faults = {"thing": [("headers", headers)]}
                result = Reader(self.store, Sources((self.mirror.address, good.address)), Policy(attempts=1, pause=0),
                                lambda line: None).read(self.item)
                self.assertEqual([attempt.outcome for attempt in result.attempts], ["unreachable", "complete"])

    def test_a_damaged_note_starts_again(self):
        for note in (b"", b"{", b"[]", b'{"address": 1, "revision": 2}', b'{"address": "x"}'):
            with self.subTest(note):
                self.store = Store(self.directory / note.hex())
                self.mirror.faults = {"thing": [("cut", 400)]}
                self.read(attempts=1)
                file, = self.store.partial.glob("*.json")
                file.write_bytes(note)
                self.assertEqual(self.read(), [("complete", 0, 400)])

    def test_no_more_than_the_locked_size_is_taken(self):
        (self.directory / "served/thing").write_bytes(self.data * 5000)
        self.mirror.faults = {"thing": [("headers", {"Content-Length": None})]}
        self.assertEqual(self.read(), [("content-mismatch", 0, 0)])
        self.assertEqual([*self.store.partial.iterdir(), *self.store.objects.iterdir()], [])

    def test_a_page_in_place_of_a_signature_does_not_hide_a_good_one(self):
        good = (FIXTURE / "iso/2026.01.01/bootstrap.tar.sig").read_bytes()
        signature = replace(self.item, kind="signature", digest=None, size=None)
        for number, bad in enumerate((b"", b"<html>not here</html>", good[:-1], good + b"x", bytes(1 << 15))):
            with self.subTest(number), Mirror(self.directory / "good") as other:
                (self.directory / "good").mkdir(exist_ok=True)
                (self.directory / "good/thing").write_bytes(good)
                (self.directory / "served/thing").write_bytes(bad)
                store = Store(self.directory / str(number))
                result = Reader(store, Sources((self.mirror.address, other.address)), Policy(pause=0),
                                lambda line: None).read(signature)
                self.assertEqual([attempt.outcome for attempt in result.attempts], ["content-mismatch", "complete"])
                self.assertEqual(result.path.read_bytes(), good)

    def test_a_redirect_may_not_leave_tls(self):
        redirects = SecureRedirects()
        for address, target, allowed in (("https://a.invalid/x", "http://b.invalid/x", False),
                                         ("https://a.invalid/x", "https://b.invalid/x", True)):
            with self.subTest(target):
                request = urllib.request.Request(address)
                if allowed:
                    self.assertEqual(redirects.redirect_request(request, None, 302, "", {}, target).full_url, target)
                else:
                    with self.assertRaises(urllib.error.HTTPError):
                        redirects.redirect_request(request, None, 302, "", {}, target)

    def test_no_server(self):
        self.mirror.address = "http://127.0.0.1:1"
        self.assertEqual(self.read(attempts=2), [("unreachable", 0, 0)] * 2)

    def test_a_changed_stored_object_is_replaced(self):
        self.read()
        self.store.path(self.item).write_bytes(b"x" * 1000)
        self.assertEqual(self.read(), [("content-mismatch", 0, 0), ("complete", 0, 0)])


class LockTest(Case):
    def lock(self, edit):
        value = parse_json((FIXTURE / "inputs.lock.json").read_bytes())
        edit(value)
        return decode(json.dumps(value).encode())

    def test_an_epoch_is_escaped_in_the_address(self):
        def edit(value):
            value["packages"][3].update(version="1:2.0-1", filename="app-1:2.0-1-x86_64.pkg.tar")
        app = next(item for item in objects_of(self.lock(edit)) if "image:core/app" in item.users)
        self.assertTrue(app.locator.endswith("/core/os/x86_64/app-1%3A2.0-1-x86_64.pkg.tar"))

    def test_one_name_for_two_files_is_refused(self):
        lock = self.lock(lambda value: value["packages"][1].update(digest="sha256:" + "0" * 64))
        with self.assertRaises(Refusal) as caught:
            objects_of(lock)
        self.assertEqual([(item.code, item.subject) for item in caught.exception.diagnostics],
                         [("conflicting-filename", "image:core/leaf")])

    def test_a_lock_that_disagrees_with_its_index_is_refused(self):
        lock = self.lock(lambda value: value["packages"][3].update(version="2.0-2", digest="sha256:" + "0" * 64))
        with Mirror(FIXTURE) as mirror:
            result = acquire(lock, Store(self.directory), Sources((mirror.address,)), Policy(pause=0))
        self.assertEqual([(item.code, item.path) for item in result.unresolved],
                         [("catalog-mismatch", "/packages/3/version"), ("catalog-mismatch", "/packages/3/digest")])

    def test_a_missing_detached_signature_is_reported(self):
        shutil.copytree(FIXTURE, self.directory / "mirror")
        (self.directory / "mirror/iso/2026.01.01/bootstrap.tar.sig").unlink()
        with Mirror(self.directory / "mirror") as mirror:
            result = acquire(self.lock(lambda value: None), Store(self.directory / "store"),
                             Sources((mirror.address,)), Policy(pause=0))
        self.assertEqual([(item.code, item.subject) for item in result.unresolved],
                         [("unavailable-object", "signature:bootstrap")])


class CommandTest(Case):
    def run_command(self, *arguments):
        return subprocess.run([sys.executable, "-B", COMMAND, "--lock", FIXTURE / "inputs.lock.json", "--store",
                               self.directory / "store", *arguments], capture_output=True, text=True, check=False)

    def test_online_then_offline(self):
        with Mirror(FIXTURE) as mirror:
            self.assertEqual(self.run_command("--mirror", mirror.address).returncode, 0)
        run = self.run_command("--offline", "--report", self.directory / "report.json")
        self.assertEqual((run.returncode, run.stdout.split()[0]), (0, "10"))
        report = json.loads((self.directory / "report.json").read_text())
        self.assertEqual({attempt["source"] for item in report["observations"] for attempt in item["attempts"]},
                         {"store"})

    def test_offline_without_a_store(self):
        run = self.run_command("--offline")
        self.assertEqual(run.returncode, 1)
        self.assertIn("ERROR: /snapshot/indexes/0: unavailable-catalog: core.db", run.stderr)
        self.assertIn("there is no source to ask (index:core)", run.stderr)

    def test_a_mirror_needs_a_secure_address(self):
        run = self.run_command("--mirror", "http://archive.example.invalid")
        self.assertEqual(run.returncode, 2)
        self.assertIn("must be an https address", run.stderr)


if __name__ == "__main__":
    unittest.main()
