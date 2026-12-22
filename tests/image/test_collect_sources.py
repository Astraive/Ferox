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

    def test_replacements_are_pinned_and_explained(self):
        for address, replacement in collect_sources.REPLACEMENTS.items():
            with self.subTest(address):
                self.assertTrue(replacement["reason"])
                if "source" in replacement:  # no checksum of the recipe covers this one
                    self.assertRegex(collect_sources.parse_source(replacement["source"])["fragment"], "^(commit|revision)=[0-9a-f]{40}$")
                else:
                    self.assertRegex(replacement["url"], "^https://")

    def test_mercurial_sources(self):
        self.assertEqual(collect_sources.parse_source("hg+https://hg.example.org/nss#tag=NSS_1_RTM"),
                         {"kind": "hg", "name": "nss", "url": "https://hg.example.org/nss", "fragment": "tag=NSS_1_RTM"})

    def test_names_follow_arch(self):
        self.assertEqual([collect_sources.project_path(name) for name in ("linux", "db5.3", "libsigc++", "tree")],
                         ["linux", "db5.3", "libsigcplusplus", "unix-tree"])
        self.assertEqual(collect_sources.release_tag("2:2.16-1"), "2-2.16-1")

    def test_recipes_that_download_are_noticed(self):
        self.assertRegex("prepare() {\n  cargo fetch --locked\n}", collect_sources.FETCHES)
        self.assertRegex("  curl -LO https://example.org/a", collect_sources.FETCHES)
        for harmless in ("build() {\n  make curl-config\n}", "makedepends=(\n  curl libarchive\n  curl\n)"):
            self.assertNotRegex(harmless, collect_sources.FETCHES)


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
        (path / ".gitattributes").write_text("code.c export-ignore\n")
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "--quiet", "-m", "one"], check=True)
        subprocess.run([*git, "tag", "v1"], check=True)
        return path

    def fetch(self, source, sums, archived=None):
        def nowhere(name):
            raise SourceError(f"no {name}")
        self.target, self.clone = self.scratch / "out.tar", self.scratch / "clone"
        return collect_sources.fetch_git(source, self.target, self.clone, sums, archived or nowhere)

    def test_git_tree_must_match_the_checksum(self):
        source = {"name": "upstream", "url": self.repository().as_uri(), "fragment": "tag=v1"}
        commit, checked, origin = self.fetch(source, {})
        self.assertEqual((len(commit), checked, origin), (40, None, source["url"]))
        # What a project leaves out of its release archives is still source code.
        self.assertCountEqual(self.names(self.target), [".gitattributes", "code.c"])
        good = hashlib.sha256(self.target.read_bytes()).hexdigest()
        self.assertEqual(self.fetch(source, {"sha256sums": good})[1], "sha256sums")
        self.assertEqual(self.fetch(source | {"fragment": f"commit={commit}"}, {"sha256sums": good})[0], commit)
        with self.assertRaisesRegex(SourceError, "does not match"):
            self.fetch(source, {"sha256sums": "0" * 64})
        with self.assertRaisesRegex(SourceError, "not pinned"):
            self.fetch(source | {"fragment": "branch=main"}, {})

    def test_arch_copy_replaces_a_dead_server(self):
        upstream = self.repository()
        source = {"name": "upstream", "url": "file:///nowhere", "fragment": "tag=v1"}
        self.assertEqual(self.fetch(source, {}, lambda name: upstream)[2], collect_sources.ARCH_SOURCES)
        with self.assertRaisesRegex(SourceError, "does not match"):
            self.fetch(source, {"sha256sums": "0" * 64}, lambda name: upstream)

    def test_gnu_files_come_from_the_first_mirror_that_answers(self):
        asked = []

        def curl(*command, **_):
            asked.append(command[-1])
            if "kernel.org" not in command[-1]:
                raise SourceError("no answer")
            Path(command[command.index("--output") + 1]).write_text("x")
        with mock.patch("collect_sources.run", curl):
            used = collect_sources.fetch_file({"url": "https://ftp.gnu.org/gnu/sed/sed-4.9.tar.xz"}, self.scratch / "sed")
            self.assertEqual(used, "https://mirrors.kernel.org/gnu/sed/sed-4.9.tar.xz")
            self.assertEqual(asked, ["https://ftpmirror.gnu.org/sed/sed-4.9.tar.xz", used])
            asked.clear()
            with self.assertRaisesRegex(SourceError, "no answer"):
                collect_sources.fetch_file({"url": "https://example.org/gnu/a"}, self.scratch / "a")
            self.assertEqual(set(asked), {"https://example.org/gnu/a"})

    def test_submodule_commit_comes_from_its_parent(self):
        path, pin = self.repository(), "1" * 40
        subprocess.run(["git", "-C", path, "update-index", "--add", "--cacheinfo", f"160000,{pin},sub/gvdb"], check=True)
        tree = subprocess.run(["git", "-C", path, "write-tree"], check=True, capture_output=True, text=True).stdout.strip()
        self.assertEqual(collect_sources.pinned_by_parent("gvdb", {"glib": (path, tree)}), pin)
        with self.assertRaisesRegex(SourceError, "nothing says"):
            collect_sources.pinned_by_parent("other", {"glib": (path, tree)})

    def test_submodules_without_a_source_are_found(self):
        path = self.repository()
        settings = path / ".gitmodules"
        settings.write_text("".join(f'[submodule "{label}"]\n\tpath = {where}\n\turl = https://example.org/{url}\n'
                                    for label, where, url in (("one", "lib/one", "first.git"), ("two", "lib/two", "second"))) + '[submodule "three"]\n\tpath = three\n\turl = ../third.git\n')
        git = ["git", "-C", path]
        subprocess.run([*git, "add", settings], check=True)
        for where in ("lib/one", "lib/two", "three"):
            subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},{where}"], check=True)
        tree = subprocess.run([*git, "write-tree"], check=True, capture_output=True, text=True).stdout.strip()
        def unlisted(*names):
            return collect_sources.unlisted_submodules(path, tree, "https://example.com/a/main.git", set(names))
        self.assertEqual(unlisted("first"), [("lib/two", "https://example.org/second", "1" * 40),
                                             ("three", "https://example.com/a/third.git", "1" * 40)])
        self.assertEqual(unlisted("one", "second", "third"), [])
        settings.write_text("")
        subprocess.run([*git, "add", settings], check=True)
        tree = subprocess.run([*git, "write-tree"], check=True, capture_output=True, text=True).stdout.strip()
        with self.assertRaisesRegex(SourceError, "nothing says where"):
            unlisted()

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
