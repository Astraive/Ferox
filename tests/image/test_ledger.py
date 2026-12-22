"""Tests of the redistribution ledger that the evidence records do not show."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/evidence")]

from ferox_image.acquire import Policy, Sources, Store, acquire  # noqa: E402
from ferox_image.admit import admit, publish  # noqa: E402
from ferox_image.documents import Refusal, parse_json, sha256  # noqa: E402
from ferox_image.ledger import decode_reviews, make_ledger, root_inventory  # noqa: E402
from ferox_image.lock import decode, serialize  # noqa: E402
from make_input_mirror import text  # noqa: E402
from mirror import Mirror  # noqa: E402

FIXTURE = ROOT / "tests/evidence/fixtures/input-mirror"
REVIEWS = ROOT / "tests/evidence/fixtures/redistribution/reviews.json"
APP = 3  # the row of image:core/app in the lock


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.lock = parse_json((FIXTURE / "inputs.lock.json").read_bytes())
        self.reviews = parse_json(REVIEWS.read_bytes())
        for row in self.lock["packages"]:
            if row["target"] == "image":
                row.update(redistribution="approved", review=f"made-up-review-{row['name']}")

    def ledger(self, shipped=None) -> dict:
        def package_file(package):
            return FIXTURE / f"repos/2026/01/02/{package.repository}/os/x86_64/{package.filename}"

        return make_ledger(decode(json.dumps(self.lock).encode()), package_file,
                           decode_reviews(json.dumps(self.reviews).encode()), shipped)

    def app(self) -> tuple[str, list[str]]:
        row = next(row for row in self.ledger()["components"] if row["key"] == "image:core/app")
        return row["verdict"], row["reasons"]

    def test_decisions_other_than_approved(self):
        for decision, result in (("conditional", ("pending", ["open-conditions"])),
                                 ("reference-only", ("excluded", ["reference-only"])),
                                 ("excluded", ("excluded", ["excluded"]))):
            with self.subTest(decision):
                self.lock["packages"][APP]["redistribution"] = decision
                self.reviews["reviews"][0]["decision"] = decision
                self.assertEqual(self.app(), result)

    def test_lock_and_review_disagree(self):
        self.reviews["reviews"][0]["decision"] = "excluded"
        self.assertEqual(self.app(), ("excluded", ["conflicting-decision", "excluded"]))

    def test_notices(self):
        notices = self.reviews["reviews"][0]["notices"]
        for name, notice, result in (
                ("changed", {**notices[0], "digest": sha256(b"")}, ("pending", ["changed-notice"])),
                ("missing", {**notices[0], "path": "usr/share/nowhere"}, ("pending", ["missing-notice"])),
                ("in another package", self.reviews["reviews"][1]["notices"][0], ("eligible", []))):
            with self.subTest(name):
                self.reviews["reviews"][0]["notices"] = [notice]
                self.assertEqual(self.app(), result)
        self.reviews["reviews"][0]["notices"] = []
        self.assertEqual(self.app(), ("pending", ["missing-notice"]))

    def test_a_resource_needs_a_source_and_its_own_bytes(self):
        self.reviews["reviews"][0]["embedded"] = [
            {"path": "usr/bin/app", "digest": sha256(text("app")), "decision": "approved"}]
        self.assertEqual(self.app(), ("pending", ["missing-resource-source"]))
        self.reviews["reviews"][0]["embedded"][0]["digest"] = sha256(b"")
        self.assertEqual(self.app(), ("pending", ["stale-resource"]))

    def test_malformed_reviews_are_refused(self):
        self.reviews["reviews"][1]["id"] = self.reviews["reviews"][0]["id"]
        self.reviews["reviews"][2].pop("reviewer")
        self.reviews["reviews"][3]["embedded"][0]["decision"] = "fine"
        with self.assertRaises(Refusal) as caught:
            decode_reviews(json.dumps(self.reviews).encode())
        self.assertEqual({(item.code, item.path) for item in caught.exception.diagnostics},
                         {("duplicate-identity", "/reviews/1/id"), ("missing-field", "/reviews/2/reviewer"),
                          ("unknown-value", "/reviews/3/embedded/0/decision")})

    def test_other_files_in_a_root(self):
        shipped = {"usr/bin/app": sha256(b"changed"), "etc/made-by-a-hook": sha256(b"hook"),
                   "etc/empty": sha256(b""), "usr/bin/view": sha256(text("view-basic"))}
        root = self.ledger(shipped)["root"]
        self.assertEqual(root["components"], {"image:core/view-basic": 1})
        self.assertEqual([(item["path"], item["reason"], item["component"]) for item in root["new"]],
                         [("etc/empty", "unowned-file", None), ("etc/made-by-a-hook", "unowned-file", None),
                          ("usr/bin/app", "changed-file", "image:core/app")])

    def test_a_root_that_cannot_be_read_whole_has_no_inventory(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with self.assertRaises(Refusal) as caught:
            root_inventory(root / "misspelled")
        self.assertEqual([item.code for item in caught.exception.diagnostics], ["missing-root"])
        (root / "secret").mkdir()
        (root / "secret/mkarchiso").write_text("a stray build tool")
        os.mkfifo(root / "pipe")
        self.assertEqual(root_inventory(root), {"secret/mkarchiso": sha256(b"a stray build tool"), "pipe": "special:p"})
        real = os.scandir

        def refusing(path):  # root can read every directory, and tests may run as root
            if Path(path).name == "secret":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)

        with unittest.mock.patch("os.scandir", refusing), self.assertRaises(PermissionError):
            root_inventory(root)

    def test_the_command(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lock = decode(json.dumps(self.lock).encode())
        (directory / "lock.json").write_bytes(serialize(lock))
        store = Store(directory / "store")
        with Mirror(FIXTURE) as mirror:
            acquire(lock, store, Sources((mirror.address,)), Policy(pause=0))
        publish(admit(lock, store), store, directory / "inputs")
        (directory / "root/usr").mkdir(parents=True)
        (directory / "root/usr/new").write_text("new")
        (directory / "root/usr/link").symlink_to("/nowhere")
        self.assertEqual(root_inventory(directory / "root"), {"usr/new": sha256(b"new"), "usr/link": "link:/nowhere"})

        def run(*arguments):
            return subprocess.run([sys.executable, "-B", ROOT / "scripts/list-redistribution.py", "--lock",
                                   directory / "lock.json", "--inputs", directory / "inputs", "--output",
                                   directory / "ledger.json", "--require-eligible", *arguments],
                                  capture_output=True, text=True, check=False)

        self.assertEqual((run("--reviews", REVIEWS).returncode, run().returncode), (0, 1))
        with_root = run("--reviews", REVIEWS, "--root", directory / "root")
        self.assertEqual(with_root.returncode, 1)
        # The notices are not in this root, so the reviews do not count for it.
        self.assertIn("4 pending in the image\n2 files in the root, 2 of them", with_root.stdout)
        (directory / "inputs/packages/app-2.0-1-x86_64.pkg.tar").unlink()
        self.assertIn("ERROR: /packages/3: invalid-input", run().stderr)


if __name__ == "__main__":
    unittest.main()
