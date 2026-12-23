"""Tests of the tool pins and of the checks for archivers, libraries and ISO files, without the pinned build root."""
from pathlib import Path
import json
import re
import struct
import sys
import tempfile
import unittest
import unittest.mock

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import archivers, iso_layout, linkage, lock, targets, toolchain  # noqa: E402
from ferox_image.assets import interpreter  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402

MANIFEST = ROOT / "image/toolchain.json"


def codes(refusal: Refusal) -> list[tuple[str, str | None]]:
    return [(item.code, item.subject) for item in refusal.diagnostics]


class CargoConfigurationTest(unittest.TestCase):
    def test_a_file_above_the_crate_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory).resolve() / "a/b"
            work.mkdir(parents=True)
            toolchain.refuse_cargo_configuration(work)
            (Path(directory) / ".cargo").mkdir()
            (Path(directory) / ".cargo/config.toml").write_text("[profile.release]\nopt-level = 0\n")
            with self.assertRaisesRegex(Refusal, "foreign-configuration.*config.toml"):
                toolchain.refuse_cargo_configuration(work)


class CommittedManifestTest(unittest.TestCase):
    """The pinned tools belong to the locked inputs and to an approved target."""

    def setUp(self):
        self.data = MANIFEST.read_bytes()
        self.manifest = toolchain.decode(self.data)
        self.lock = lock.decode((ROOT / "image/inputs.lock.json").read_bytes())

    def test_spelling(self):
        self.assertEqual(toolchain.serialize(self.manifest), self.data)

    def test_same_snapshot_target_and_versions_as_the_lock(self):
        policy = targets.decode((ROOT / "image/targets.json").read_bytes())
        self.assertEqual(self.manifest.snapshot, self.lock.snapshot.identity)
        self.assertIn(self.manifest.architecture, policy.architectures.values())
        locked = {package.name: package.version for package in self.lock.packages if package.target == "build"}
        for tool in self.manifest.tools:
            if tool.use == "image":
                self.assertEqual(tool.version, locked[tool.package], tool.name)

    def test_the_host_tools_are_those_the_build_asks_for(self):
        script = (ROOT / "scripts/build-iso.sh").read_text()
        self.assertEqual(self.manifest.host, tuple(sorted(re.search(r"^for name in (.+); do$", script,
                                                                    re.MULTILINE)[1].split())))


class ManifestTest(unittest.TestCase):
    def test_wrong_manifests(self):
        cases = {
            "tool without a file": (lambda value: value["tools"][0].update(files={}), "invalid-value",
                                    "/tools/0/files"),
            "path that leaves the root": (lambda value: value["tools"][0].update(files={"../x": "sha256:" + "0" * 64}),
                                          "invalid-value", "/tools/0/files"),
            "short digest": (lambda value: value["tools"][0].update(files={"usr/bin/x": "sha256:0"}),
                             "wrong-digest-length", "/tools/0/files/usr~1bin~1x"),
            "tool listed twice": (lambda value: value["tools"].append(value["tools"][0]), "duplicate-identity",
                                  "/tools"),
            "no target": (lambda value: value["target"].pop("gcc"), "missing-field", "/target/gcc"),
        }
        for name, (edit, code, path) in cases.items():
            value = json.loads(MANIFEST.read_bytes())
            edit(value)
            with self.subTest(name), self.assertRaises(Refusal) as caught:
                toolchain.decode(json.dumps(value).encode())
            self.assertEqual([(item.code, item.path) for item in caught.exception.diagnostics], [(code, path)])


class RootTest(unittest.TestCase):
    """A made-up build root with one tool, and compilers that are small scripts."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.compiler("gcc", "x86_64-pc-linux-gnu")
        desc = self.root / "var/lib/pacman/local/gcc-1-1/desc"
        desc.parent.mkdir(parents=True)
        desc.write_text("%NAME%\ngcc\n\n%VERSION%\n1-1\n\n%ARCH%\nx86_64\n")
        self.path("cc1").write_text("the part of gcc that does the work")
        self.path("ld").write_text("the linker")
        tools = (toolchain.Tool("gcc", "compile", "gcc", "1-1", self.digests("gcc", "cc1")),
                 toolchain.Tool("binutils", "compile", "gcc", "1-1", self.digests("ld")))
        self.approved = toolchain.Toolchain("sha256:" + "0" * 64, "x86_64", {"gcc": "x86_64-pc-linux-gnu"}, (), tools)

    def path(self, name: str) -> Path:
        return self.root / "usr/bin" / name

    def digests(self, *names: str) -> dict[str, str]:
        return {f"usr/bin/{name}": sha256(self.path(name).read_bytes()) for name in names}

    def compiler(self, name: str, target: str) -> None:
        """It answers like gcc, and leaves its environment behind when it is asked to compile."""
        self.path(name).parent.mkdir(parents=True, exist_ok=True)
        self.path(name).write_text(f"#!/bin/sh\ncase $1 in -dumpmachine) echo {target} ;; -dumpfullversion) echo 1 ;; "
                                   f"*) export -p >{self.root}/compiled ;; esac\n")
        self.path(name).chmod(0o755)

    def compare(self, architecture="x86_64", snapshot="sha256:" + "0" * 64) -> list[tuple[str, str | None]]:
        try:
            measured = toolchain.measure(self.approved, self.root, "var/lib/pacman/local")
            toolchain.compare(self.approved, measured, architecture, snapshot)
        except Refusal as refusal:
            return codes(refusal)
        return []

    def test_each_kind_of_change_has_its_own_code(self):
        self.assertEqual(self.compare(), [])
        self.assertEqual(self.compare(architecture="aarch64"), [("mismatched-target", "aarch64")])
        self.assertEqual(self.compare(snapshot="sha256:1"), [("changed-snapshot", "sha256:1")])
        self.compiler("gcc", "x86_64-linux-gnu")
        self.assertEqual(self.compare(), [("changed-tool", "gcc")])
        self.path("gcc").unlink()
        self.assertEqual(self.compare(), [("missing-tool", "gcc")])

    def test_a_compiler_is_checked_before_it_compiles(self):
        def compile_with(name):
            toolchain.compile_c(self.approved, self.path(name), "x86_64", [Path("x.c")], self.root / "x")

        self.compiler("other", "aarch64-linux-gnu")
        with self.assertRaises(Refusal) as caught:
            compile_with("other")
        self.assertEqual([code for code, _ in codes(caught.exception)],
                         ["wrong-compiler-target", "unapproved-compiler"])
        self.assertFalse((self.root / "compiled").exists())
        with unittest.mock.patch.dict("os.environ", GCC_EXEC_PREFIX="/elsewhere/", COMPILER_PATH="/elsewhere"):
            compile_with("gcc")
        self.assertNotIn("elsewhere", (self.root / "compiled").read_text())

    def test_every_pinned_file_of_a_compiler_counts(self):
        """The program can be the pinned one and still start or load another one."""
        def approve(path):
            with self.assertRaises(Refusal) as caught:
                toolchain.approve_compiler(self.approved, "gcc", path, "x86_64")
            finding, = caught.exception.diagnostics
            return finding.code, finding.related

        with (self.path("cc1")).open("a") as stream:
            stream.write("changed")
        self.assertEqual(approve(self.path("gcc")), ("unapproved-compiler", ("usr/bin/cc1",)))
        (self.root / "gcc").symlink_to(self.path("gcc"))  # a link does not lead away from the files that are compared
        self.assertEqual(approve(self.root / "gcc"), ("unapproved-compiler", ("usr/bin/cc1",)))
        self.path("ld").unlink()
        self.assertEqual(approve(self.path("gcc")), ("unapproved-compiler", ("usr/bin/cc1", "usr/bin/ld")))
        (self.root / "gcc").unlink()
        self.path("gcc").rename(self.root / "gcc")
        self.assertEqual(approve(self.root / "gcc"), ("unapproved-compiler", ()))

    def test_a_missing_host_tool(self):
        with self.assertRaisesRegex(Refusal, "missing-tool.*no-such-tool"):
            toolchain.host_tools(["sh", "no-such-tool"])


class TraceTest(unittest.TestCase):
    def test_scripts_bring_their_interpreter_and_data_does_not_count(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory, "script")
            script.write_text("#!/bin/sh\n")
            log = (f'10 execve("{script}", ["script"], 0x7ffd /* 3 vars */) = 0\n'
                   f'11 openat(AT_FDCWD, "{__file__}", O_RDONLY|O_CLOEXEC) = 3\n'
                   '11 openat(AT_FDCWD, "relative", O_RDONLY) = 3\n')
            files = toolchain.effective_files(log)
        self.assertIn(str(script.resolve()), files)
        self.assertIn(str(Path("/bin/sh").resolve()), files)
        self.assertNotIn(__file__, files)
        loader = interpreter(Path("/bin/sh").resolve().read_bytes())
        self.assertIn(str(Path(loader).resolve()), files)


class LinkageTest(unittest.TestCase):
    def test_loader_configuration_is_read_inside_the_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "etc/ld.so.conf.d").mkdir(parents=True)
            (root / "etc/ld.so.conf").write_text("# comment\n/usr/one\ninclude /etc/ld.so.conf.d/*.conf\n")
            (root / "etc/ld.so.conf.d/two.conf").write_text("/usr/two # why\n")
            self.assertEqual(list(linkage.loader_directories(root)), ["/usr/one", "/usr/two"])

    def test_a_program_of_this_computer_does_not_run_in_an_empty_root(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(Refusal) as caught:
            linkage.check(Path("/bin/sh").resolve(), Path(directory), builder=Path("/"))
        self.assertIn(("unresolved-library", "libc.so.6"), codes(caught.exception))
        with self.assertRaisesRegex(Refusal, "not-a-program"):
            linkage.check(Path(__file__), Path("/"))


class ArchiverTest(unittest.TestCase):
    def test_a_lost_property_is_named_with_its_path(self):
        before = {"file": dict.fromkeys(archivers.PROPERTIES, "a"), "other": dict.fromkeys(archivers.PROPERTIES, "a")}
        after = {"file": before["file"] | {"ownership": "b"}}
        lost = archivers.capabilities(before, after)
        self.assertEqual((lost["ownership"], lost["mode"]), (["file", "other"], ["other"]))


class IsoTest(unittest.TestCase):
    def test_a_file_without_a_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "x.iso")
            path.write_bytes(bytes(100_000))
            with self.assertRaisesRegex(Refusal, "not-an-iso"):
                iso_layout.inspect(path)

    def test_catalog_with_a_second_platform_and_a_damaged_one(self):
        validation = bytearray(struct.pack("<BBH24sHBB", 1, 0, 0, b"", 0, 0x55, 0xAA))
        struct.pack_into("<H", validation, 28, -sum(struct.unpack("<16H", validation)) & 0xFFFF)
        entry = struct.pack("<BBHBBHI20x", 0x88, 0, 0, 0, 0, 4, 100)
        header = struct.pack("<BBH28x", 0x91, 0xEF, 1)
        catalog = bytes(validation) + entry + header + entry
        entries = iso_layout.read_catalog(catalog.ljust(2048, b"\0"))
        self.assertEqual([(item["platform"], item["sector"]) for item in entries], [("bios", 100), ("uefi", 100)])
        with self.assertRaisesRegex(Refusal, "damaged-catalog"):
            iso_layout.read_catalog(b"\2" + catalog[1:].ljust(2047, b"\0"))


if __name__ == "__main__":
    unittest.main()
