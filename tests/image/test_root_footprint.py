"""Staged footprint observations; all payloads and ownership records are disposable fixtures."""
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))
from ferox_image import inventory, root_ledger  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402

CHECK = ROOT / "scripts/check-root-footprint.py"


class FootprintTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.root = self.work / "root"
        self.root.mkdir()
        (self.root / "a").write_bytes(b"A" * 8192)
        (self.root / "copy").write_bytes((self.root / "a").read_bytes())
        (self.root / "empty").touch()
        with (self.root / "sparse").open("wb") as stream:
            stream.seek(65535)
            stream.write(b"S")
        (self.work / "outside").write_bytes(b"not in root")
        (self.root / "symbolic").symlink_to("../outside")
        self.frozen = self.work / "frozen.json.gz"
        self.ledger = self.work / "ledger.json"

    def records(self):
        rows = inventory.take(self.root)
        contributed = {path: {owner: rows[path]} for path, owner in (
            ("a", "alpha"), ("copy", "alpha"), ("alias", "beta"), ("nested", "alpha")) if path in rows}
        profile = tuple(path for path in ("symbolic", "empty", "nested", "nested/keep", "profile-only") if path in rows)
        origins, found = root_ledger.account(rows, contributed, profile, {
            "generated": {"sparse": {"by": "fixture", "why": "synthetic payload"}}, "replaced": {}})
        self.assertEqual(found, [])
        self.frozen.write_bytes(gzip.compress(inventory.encode(rows), mtime=0))
        self.ledger.write_text(json.dumps({"paths": origins}), encoding="utf-8")
        return rows

    def call(self):
        return subprocess.run([sys.executable, "-B", CHECK, self.root, "--frozen", self.frozen, "--ledger", self.ledger],
                              capture_output=True, text=True, timeout=10, check=False)

    def report(self):
        run = self.call()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        return json.loads(run.stdout)

    def test_reference_and_second_hardlink_share_allocation_but_not_path_size(self):
        rows = self.records()
        reference = self.report()
        self.assertEqual(reference["scope"], "supplied-staged-root")
        self.assertEqual(reference["inputs"]["inventoryIdentity"], inventory.identity(rows))
        self.assertEqual(reference["inputs"]["frozenSha256"], sha256(self.frozen.read_bytes()))
        self.assertEqual(reference["inputs"]["ledgerSha256"], sha256(self.ledger.read_bytes()))
        sizes = [(self.root / name).stat() for name in ("a", "copy", "empty", "sparse")]
        logical = sum(item.st_size for item in sizes)
        allocated = sum(item.st_blocks * 512 for item in sizes)
        self.assertEqual(reference["totals"], {"regularPaths": 4, "distinctInodes": 4,
                         "logicalPathBytes": logical, "uniqueInodeLogicalBytes": logical,
                         "allocatedEstimateBytes": allocated})
        digest = rows["a"]["digest"]
        group = next(row for row in reference["byContent"] if row["digest"] == digest)
        self.assertEqual(group["distinctInodes"], 2)  # equal content is not evidence of shared physical storage
        self.assertEqual(group["allocatedEstimateBytes"], sum(item.st_blocks * 512 for item in sizes[:2]))
        empty = next(row for row in reference["byPathOwner"] if row["origins"] == ["profile"])
        self.assertEqual((empty["regularPaths"], empty["logicalPathBytes"]), (1, 0))
        sparse = next(row for row in reference["byInodeOwner"] if row["origins"] == ["build:fixture"])
        self.assertEqual((sparse["uid"], sparse["gid"], sparse["uniqueInodeLogicalBytes"], sparse["allocatedEstimateBytes"]),
                         (sizes[3].st_uid, sizes[3].st_gid, sizes[3].st_size, sizes[3].st_blocks * 512))

        (self.root / "alias").hardlink_to(self.root / "a")
        linked = self.records()
        self.assertEqual(linked["alias"]["sameFileAs"], "a")
        contrast = self.report()
        self.assertEqual(contrast["totals"], reference["totals"] | {
            "regularPaths": 5, "logicalPathBytes": logical + sizes[0].st_size})
        self.assertEqual(next(row for row in contrast["byContent"] if row["digest"] == digest)["distinctInodes"], 2)
        shared = next(row for row in contrast["byInodeOwner"] if row["origins"] == ["package:alpha", "package:beta"])
        self.assertEqual(shared["distinctInodes"], 1)
        self.assertEqual(shared["allocatedEstimateBytes"], sizes[0].st_blocks * 512)
        self.assertEqual(sum(row["allocatedEstimateBytes"] for row in contrast["byInodeOwner"]), allocated)
        self.assertEqual(sum(row["logicalPathBytes"] for row in contrast["byPathOwner"]), logical + sizes[0].st_size)
        self.assertEqual(inventory.take(self.root), linked)  # unchanged original canonical rows and topology
        self.assertNotIn("st_blocks", inventory.encode(linked).decode())

    def test_mismatched_frozen_or_ledger_refused_without_report(self):
        self.records()
        (self.root / "a").write_bytes(b"different")
        run = self.call()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("other-inventory", run.stderr)
        self.assertEqual(run.stdout, "")
        self.records()
        original = json.loads(self.ledger.read_text())
        for ledger in ({"paths": {k: v for k, v in original["paths"].items() if k != "a"}},
                       {"paths": original["paths"] | {"copy": {"by": "packages", "names": []}}},
                       {"paths": original["paths"] | {"copy": {"by": "holds", "path": "a"}}},
                       {"paths": original["paths"] | {"extra": {"by": "profile"}}}):
            with self.subTest(ledger=ledger):
                self.ledger.write_text(json.dumps(ledger))
                run = self.call()
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn("invalid-ledger", run.stderr)
                self.assertEqual(run.stdout, "")
        self.ledger.write_text('{"paths": {}, "paths": {}}')
        run = self.call()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("invalid-ledger", run.stderr)
        self.assertEqual(run.stdout, "")

    def test_corrupt_frozen_refused_without_report(self):
        self.records()
        self.frozen.write_bytes(b"\x1f\x8b")
        run = self.call()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("invalid-frozen", run.stderr)
        self.assertEqual(run.stdout, "")

    def test_payload_changed_after_digest_refused(self):
        from ferox_image import footprint
        self.records()
        digest = inventory.file_digest

        def change(path):
            value = digest(path)
            if path == self.root / "a":
                path.write_bytes(b"changed after hashing")
            return value

        with mock.patch.object(inventory, "file_digest", side_effect=change):
            with self.assertRaisesRegex(Refusal, "unstable-root"):
                footprint.measure(self.root, self.frozen.read_bytes(), self.ledger.read_bytes())

    def test_directory_profile_override_is_not_an_actual_ledger_origin(self):
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "keep").touch()
        (self.root / "profile-only").mkdir()
        self.records()
        ledger = json.loads(self.ledger.read_text())
        self.assertEqual(ledger["paths"]["nested"], {"by": "packages", "names": ["alpha"]})
        self.assertEqual(ledger["paths"]["profile-only"], {"by": "profile"})
        self.report()  # package-owned directory with a profile contribution is valid, and not a replacement
        ledger["paths"]["nested"] = {"by": "profile", "instead": ["alpha"], "why": "impossible directory override"}
        self.ledger.write_text(json.dumps(ledger))
        run = self.call()
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("invalid-ledger", run.stderr)
        self.assertEqual(run.stdout, "")

    def test_nested_new_path_between_enumeration_and_stat_is_refused(self):
        from ferox_image import footprint
        nested = self.root / "nested"
        nested.mkdir()
        (nested / "keep").touch()
        self.records()
        status = nested.stat()
        original_row = inventory._row

        def add_after_enumeration(path, name, first, observe=None):
            if name == "nested":
                (nested / "extra").write_bytes(b"not in the frozen names")
                os.utime(nested, ns=(status.st_atime_ns, status.st_mtime_ns))
            return original_row(path, name, first, observe)

        with mock.patch.object(inventory, "_row", side_effect=add_after_enumeration):
            with self.assertRaisesRegex(Refusal, "unstable-root"):
                footprint.measure(self.root, self.frozen.read_bytes(), self.ledger.read_bytes())


if __name__ == "__main__":
    unittest.main()
