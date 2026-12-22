"""Checks of the source collector that need no network and no Arch package."""
from pathlib import Path
from unittest import mock
import hashlib
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))
import build_records  # noqa: E402
import collect_sources  # noqa: E402
from collect_sources import SourceError  # noqa: E402

SRCINFO = """pkgbase = sample
\tpkgver = 1.2
\tsource = sample-1.2.tar.xz::https://example.org/dl?v=1.2
\tsource = fix.patch
\tsource = git+https://example.org/tool.git#tag=v3?signed
\tsha256sums = aaaa
\tsha256sums = SKIP
\tsha256sums = cccc
\tsource_x86_64 = https://example.org/blob%20x.bin
\tsha256sums_x86_64 = dddd

pkgname = sample
\tsource = never-read
"""


class ParsingTest(unittest.TestCase):
    def test_sources_keep_their_own_checksums(self):
        found = collect_sources.sources(collect_sources.parse_srcinfo(SRCINFO))
        self.assertEqual([sums for _, sums in found],
                         [{"sha256sums": "aaaa"}, {}, {"sha256sums": "cccc"}, {"sha256sums": "dddd"}])
        self.assertEqual([collect_sources.parse_source(entry) for entry, _ in found], [
            {"kind": "file", "name": "sample-1.2.tar.xz", "url": "https://example.org/dl?v=1.2", "fragment": ""},
            {"kind": "local", "name": "fix.patch"},
            {"kind": "git", "name": "tool", "url": "https://example.org/tool.git", "fragment": "tag=v3"},
            {"kind": "file", "name": "blob x.bin", "url": "https://example.org/blob%20x.bin", "fragment": ""}])

    def test_a_missing_checksum_entry_is_an_error(self):
        with self.assertRaisesRegex(SourceError, "1 entries for 2 sources"):
            collect_sources.sources({"source": ["a", "b"], "b2sums": ["x"]})

    def test_a_name_cannot_leave_the_directory(self):
        for entry in ("../x::https://example.org/a", "https://example.org/", "..::https://example.org/a",
                      "https://example.org/%2e%2e"):
            with self.subTest(entry), self.assertRaises(SourceError):
                collect_sources.parse_source(entry)

    def test_names_follow_arch(self):
        self.assertEqual([collect_sources.project_path(name) for name in ("linux", "db5.3", "libsigc++", "tree")],
                         ["linux", "db5.3", "libsigcplusplus", "unix-tree"])
        self.assertEqual(collect_sources.release_tag("2:2.16-1"), "2-2.16-1")

    def test_recipes_that_download_are_noticed(self):
        self.assertRegex("prepare() {\n  cargo fetch --locked\n}", collect_sources.FETCHES)
        self.assertNotRegex("build() {\n  make curl-config\n}", collect_sources.FETCHES)


class CollectingTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        patcher = mock.patch("collect_sources.time.sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def names(path):
        with tarfile.open(path) as archive:
            return archive.getnames()

    def repository(self):
        path = self.scratch / "upstream"
        git = ["git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@example.org"]
        subprocess.run(["git", "init", "--quiet", path], check=True)
        (path / "code.c").write_text("int main;\n")
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "--quiet", "-m", "one"], check=True)
        subprocess.run([*git, "tag", "v1"], check=True)
        return path

    def test_git_tree_must_match_the_checksum(self):
        upstream = self.repository()
        source = {"url": f"file://{upstream}", "fragment": "tag=v1"}
        target = self.scratch / "out.tar"
        good = hashlib.sha256(subprocess.run(["git", "-C", upstream, "archive", "--format=tar", "v1"],
                                             check=True, capture_output=True).stdout).hexdigest()
        commit, checked = collect_sources.fetch_git(source, target, self.scratch, {"sha256sums": good})
        self.assertEqual((len(commit), checked), (40, "sha256sums"))
        self.assertEqual(self.names(target), ["code.c"])
        with self.assertRaisesRegex(SourceError, "does not match"):
            collect_sources.fetch_git(source, target, self.scratch, {"sha256sums": "0" * 64})
        with self.assertRaisesRegex(SourceError, "not pinned"):
            collect_sources.fetch_git(source | {"fragment": "branch=main"}, target, self.scratch, {})

    def test_packing_respects_the_size_limit(self):
        records = []
        for name in ("a-1", "b-1", "c-1"):
            (self.scratch / "tree" / name).mkdir(parents=True)
            (self.scratch / "tree" / name / "file").write_bytes(b"x" * 40_000)
            records.append({"directory": name})
        with mock.patch("collect_sources.PART_BYTES", 100_000):
            parts = collect_sources.pack(records, self.scratch, "9")
        self.assertEqual(parts, ["ferox-9-sources-1.tar", "ferox-9-sources-2.tar"])
        self.assertEqual([record["archive"][-5] for record in records], ["1", "1", "2"])
        self.assertIn("ferox-9-sources/c-1/file", self.names(self.scratch / parts[1]))
        with mock.patch("collect_sources.PART_BYTES", 10), self.assertRaisesRegex(SourceError, "size limit"):
            (self.scratch / "tree/a-1").mkdir()
            collect_sources.pack(records[:1], self.scratch, "9")


class LicenseTableTest(unittest.TestCase):
    def test_packages_without_a_license_text_are_named(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "usr/share/licenses/spdx").mkdir(parents=True)
            (root / "usr/share/licenses/spdx/GPL-2.0-only.txt").write_text("text")
            files = {"own": "%FILES%\nusr/share/licenses/own/\nusr/share/licenses/own/COPYING\n", "common": "%FILES%\n",
                     "none": "%FILES%\nusr/share/licenses/none/\n"}
            packages = []
            for package, listing in files.items():
                (root / f"var/lib/pacman/local/{package}-1").mkdir(parents=True)
                (root / f"var/lib/pacman/local/{package}-1/files").write_text(listing)
                packages.append({"name": package, "version": "1",
                                 "licenseMetadata": ["GPL-2.0-only"] if package == "common" else ["MIT"]})
            table, problems = build_records.license_table(root, packages)
        self.assertEqual(problems, ["none (MIT) has no license text in the image"])
        self.assertIn("own 1\n  license: MIT\n  text: /usr/share/licenses/own\n", table)
        self.assertIn("text: /usr/share/licenses/spdx/GPL-2.0-only.txt", table)


if __name__ == "__main__":
    unittest.main()
