#!/usr/bin/env python3
"""Change copies of the real workspace in ways that scripts/check-workspace.py has to refuse. Needs cargo."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1]
MANIFEST = """[package]
name = "{name}"
version.workspace = true
edition.workspace = true
publish.workspace = true

[lints]
workspace = true
"""


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ferox-workspace-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "workspace"
        self.root.mkdir()
        for name in ("Cargo.toml", "Cargo.lock", "rust-toolchain.toml"):
            shutil.copy(SOURCE / name, self.root)
        shutil.copytree(SOURCE / "crates", self.root / "crates")

    def check(self) -> tuple[int, str]:
        done = subprocess.run([sys.executable, "-I", "-B", SOURCE / "scripts/check-workspace.py", self.root],
                              capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def refused(self, *reasons: str):
        status, said = self.check()
        self.assertEqual(status, 1, said)
        for reason in reasons:
            self.assertIn(reason, said)

    def member(self, name: str, source: str, more: str = ""):
        directory = self.root / "crates" / name
        shutil.rmtree(directory, ignore_errors=True)  # the real one, which can have come since
        (directory / "src").mkdir(parents=True)
        (directory / "Cargo.toml").write_text(MANIFEST.format(name=name) + more, encoding="utf-8")
        (directory / "src/lib.rs").write_text(source, encoding="utf-8")

    def append(self, path: str, text: str):
        with (self.root / path).open("a", encoding="utf-8") as file:
            file.write(text)

    def change_inventory(self, change):
        path = self.root / "crates/inventory.json"
        inventory = json.loads(path.read_text(encoding="utf-8"))
        change(inventory["crates"])
        path.write_text(json.dumps(inventory), encoding="utf-8")

    def test_the_workspace_as_it_is(self):
        status, said = self.check()
        self.assertEqual(status, 0, said)
        self.assertRegex(said, r"^\d+ of 16 planned crates are active: ")

    def test_a_planned_crate_without_code(self):
        for source in ("", "//! Updates.\n", "pub fn update() {}\n"):
            with self.subTest(source=source):
                self.member("ferox-updates", source)
                self.refused("ferox-updates: a placeholder, without any code", "ferox-updates: it has no test")
                shutil.rmtree(self.root / "crates/ferox-updates")

    def test_a_crate_that_says_what_it_will_do(self):
        self.member("ferox-updates", "pub fn update() { todo!() }\n#[cfg(test)]\nmod tests { #[test]\nfn t() {} }\n")
        self.refused("ferox-updates: some of its code is not written yet")

    def test_a_crate_that_nobody_planned(self):
        self.member("ferox-extras", "pub fn one() -> u8 { 1 }\n")
        self.refused("ferox-extras: it is not in the inventory")

    def test_a_directory_without_a_manifest(self):
        (self.root / "Cargo.toml").write_text(
            (self.root / "Cargo.toml").read_text(encoding="utf-8").replace('"crates/*"', '"crates/ferox-core", "crates/ferox-cli"'),
            encoding="utf-8")
        (self.root / "crates/ferox-fleet").mkdir()
        self.refused("crates/ferox-fleet: this directory is no member of the workspace")

    def test_an_edge_that_is_not_allowed(self):
        self.member("ferox-config", "pub fn one() -> u8 { 1 }\n")
        for section in ("dependencies", "dev-dependencies", "build-dependencies"):
            with self.subTest(section=section):
                path = self.root / "crates/ferox-config/Cargo.toml"
                path.write_text(MANIFEST.format(name="ferox-config")
                                + f'\n[{section}]\nferox-cli = {{ path = "../ferox-cli" }}\n', encoding="utf-8")
                self.refused("ferox-config: it may not use ferox-cli")

    def test_a_circle_through_a_development_dependency(self):
        self.change_inventory(lambda crates: crates[0]["mayUse"].append("ferox-api"))
        self.refused("ferox-core: it may use no other crate", "the crates use each other in a circle")
        self.setUp()
        self.append("crates/ferox-core/Cargo.toml", '\n[target."cfg(unix)".dev-dependencies]\nferox-cli = { path = "../ferox-cli" }\n')
        self.refused("ferox-core: it may not use ferox-cli", "the crates use each other in a circle")

    def test_a_crate_from_somewhere_else(self):
        self.member("ferox-config", "pub fn one() -> u8 { 1 }\n",
                    '\n[dependencies]\nhelper = { path = "../../../helper" }\nferox-core = "1"\n')
        helper = self.root.parent / "helper"
        (helper / "src").mkdir(parents=True)
        (helper / "Cargo.toml").write_text('[package]\nname = "helper"\n', encoding="utf-8")
        (helper / "src/lib.rs").touch()
        self.refused("ferox-config: helper is neither a crate of Ferox nor from the registry",
                     "ferox-config: ferox-core has to come from this workspace")

    def test_a_crate_from_git_or_another_registry(self):
        for source in ('git = "https://example.org/evil.git"', 'version = "1", registry-index = "sparse+https://example.org/index/"'):
            with self.subTest(source=source):
                self.setUp()
                self.append("crates/ferox-core/Cargo.toml", f'\n[target."cfg(unix)".dependencies]\nevil = {{ {source} }}\n')
                self.refused("ferox-core: evil is neither a crate of Ferox nor from the registry")

    def test_a_replaced_crate(self):
        self.append("Cargo.toml", '\n[patch.crates-io]\nserde = { git = "https://example.org/serde.git" }\n')
        self.refused("Cargo.toml: [patch] would replace crates of the registry")
        self.setUp()
        self.append("Cargo.toml", '\n[replace]\n"serde:1.0.0" = { path = "../serde" }\n')
        self.refused("Cargo.toml: [replace] would replace crates of the registry")

    def test_a_lock_with_a_crate_from_somewhere_else(self):
        for source in ("", 'source = "git+https://example.org/serde.git#0123456789abcdef0123456789abcdef01234567"\n'):
            with self.subTest(source=source):
                self.setUp()
                self.append("Cargo.lock", f'\n[[package]]\nname = "deep"\nversion = "1.0.0"\n{source}')
                self.refused("Cargo.lock: deep 1.0.0 is not from the registry")

    def test_a_library_before_its_program(self):
        source = "pub fn one() -> u8 { 1 }\n#[cfg(test)]\nmod tests { #[test]\nfn t() {} }\n"
        self.member("ferox-installer", source)
        self.assertEqual(self.check()[0], 0)

    def test_another_kind_of_build_target(self):
        self.append("crates/ferox-core/Cargo.toml", '\n[[bin]]\nname = "ferox"\npath = "src/lib.rs"\n')
        self.refused("ferox-core: it has the programs ['ferox'], not []")

    def test_an_inventory_that_lost_a_crate(self):
        self.change_inventory(lambda crates: crates.pop())
        self.refused("the inventory has 15 different crates, not 16")

    def test_a_loose_toolchain_and_a_missing_lock(self):
        (self.root / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "stable"\n', encoding="utf-8")
        (self.root / "Cargo.lock").unlink()
        self.refused("rust-toolchain.toml does not name one exact version", "Cargo.lock is missing")


if __name__ == "__main__":
    unittest.main()
