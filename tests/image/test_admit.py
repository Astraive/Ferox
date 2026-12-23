"""Tests of verification and admission that the evidence records do not show: keys, archives and the command."""
from dataclasses import replace
from pathlib import Path
import json
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
import unittest.mock

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/evidence")]

from ferox_image.acquire import Policy, Sources, Store, acquire, objects_of  # noqa: E402
from ferox_image.admit import admit, check, publish  # noqa: E402
from ferox_image.archives import information, inventory  # noqa: E402
from ferox_image.documents import Refusal, parse_json, sha256  # noqa: E402
from ferox_image.lock import decode  # noqa: E402
from ferox_image.verify import Keyring  # noqa: E402
from make_input_mirror import Keys, package  # noqa: E402
from mirror import Mirror  # noqa: E402

FIXTURE = ROOT / "tests/evidence/fixtures/input-mirror"
COMMAND = ROOT / "scripts/admit-image-inputs.py"


class KeyringTest(unittest.TestCase):
    """The trust model on keys made here: three main keys, and packagers that they vouch for or not."""

    @classmethod
    def setUpClass(cls):
        cls.directory = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.data = b"some package\n"
        cls.file = cls.directory / "file"
        cls.file.write_bytes(cls.data)
        keys = cls.enterClassContext(Keys())
        masters = tuple(keys.new(f"master-{number}") for number in (1, 2, 3))
        cls.good, cls.revoked = keys.new("good", masters), keys.new("revoked", masters)
        cls.weak = keys.new("weak", masters[:2])
        cls.expired = keys.new("expired", masters, expires="1d")
        everyone = (*masters, cls.good, cls.revoked, cls.weak, cls.expired)
        cls.signatures = {key: keys.sign(key, cls.data) for key in everyone}
        cls.signatures["other"] = keys.sign(cls.good, b"another package\n")
        cls.signatures["unknown"] = keys.sign(keys.new("unknown", masters), cls.data)
        (cls.directory / "keyring").write_bytes(
            package("test-keyring", "1-1", keys.keyring(everyone, masters, (cls.revoked,)), "any")["data"])
        (cls.directory / "empty").write_bytes(package("test-keyring", "1-1", {}, "any")["data"])
        cls.keyring = cls.enterClassContext(Keyring(cls.directory / "keyring"))

    def code(self, signature: bytes, required: str | None = None) -> str | None:
        return self.keyring.check(self.file, signature, required)[0]

    def test_packagers(self):
        for name, key, code in (("vouched for by three", self.good, None), ("by two", self.weak, "untrusted-key"),
                                ("listed as revoked", self.revoked, "revoked-key"),
                                ("expired", self.expired, "expired-key"),
                                ("not in the keyring", "unknown", "unknown-key"),
                                ("good, for other bytes", "other", "bad-signature")):
            with self.subTest(name):
                self.assertEqual(self.code(self.signatures[key]), code)

    def test_the_signer_is_named(self):
        self.assertEqual(self.keyring.check(self.file, self.signatures[self.good])[2], self.good)

    def test_a_required_key_is_the_only_one(self):
        self.assertIsNone(self.code(self.signatures[self.good], self.good))
        self.assertEqual(self.code(self.signatures[self.good], self.weak), "wrong-key")
        self.assertEqual(self.code(self.signatures[self.revoked], self.revoked), "revoked-key")

    def test_not_one_signature(self):
        self.assertEqual(self.code(b"not a signature"), "unreadable-signature")
        self.assertEqual(self.code(b""), "unreadable-signature")
        self.assertEqual(self.code(self.signatures[self.good] * 2), "unreadable-signature")

    def test_a_package_without_keys(self):
        with self.assertRaises(Refusal) as caught:
            Keyring(self.directory / "empty")
        self.assertEqual(caught.exception.diagnostics[0].code, "missing-keyring")


class ArchiveTest(unittest.TestCase):
    def test_a_compressed_package(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (directory / "root/usr/bin").mkdir(parents=True)
        (directory / "root/.PKGINFO").write_text("# made up\npkgname = thing\ndepend = a\ndepend = b>=1\n")
        (directory / "root/usr/bin/thing").write_bytes(b"x" * 3_000_000)
        (directory / "root/usr/bin/link").symlink_to("thing")
        (directory / "root/usr/bin/same").hardlink_to(directory / "root/usr/bin/thing")
        with tarfile.open(directory / "thing.tar", "w") as archive:
            for name in (".PKGINFO", "usr/bin/thing", "usr/bin/link", "usr/bin/same"):
                archive.add(directory / "root" / name, name)
        subprocess.run(["zstd", "--quiet", directory / "thing.tar", "-o", directory / "thing.pkg.tar.zst"], check=True)
        for name in ("thing.tar", "thing.pkg.tar.zst"):
            with self.subTest(name):
                self.assertEqual(information(directory / name, ".PKGINFO"),
                                 {"pkgname": ["thing"], "depend": ["a", "b>=1"]})
                self.assertEqual(information(directory / name, ".BUILDINFO"), {})
                files = inventory(directory / name)
                self.assertEqual(list(files), ["usr/bin/thing", "usr/bin/link", "usr/bin/same"])
                self.assertEqual((files["usr/bin/link"], files["usr/bin/same"]), ("link:thing", files["usr/bin/thing"]))


class DirectoryTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = (FIXTURE / "inputs.lock.json").read_bytes()
        self.lock = decode(self.data)
        self.store, self.output = Store(self.directory / "store"), self.directory / "inputs"
        with Mirror(FIXTURE) as mirror:
            acquire(self.lock, self.store, Sources((mirror.address,)), Policy(pause=0))

    def codes(self, action) -> list[str]:
        with self.assertRaises(Refusal) as caught:
            action()
        return [item.code for item in caught.exception.diagnostics]

    def publish(self):
        publish(admit(self.lock, self.store), self.store, self.output)

    def test_what_was_there_before_stays(self):
        (self.directory / "inputs.part").mkdir()
        (self.directory / "inputs.part/file").write_text("nobody knows whose")
        self.assertEqual(self.codes(self.publish), ["existing-output"])
        (self.directory / "inputs.part/file").unlink()
        (self.directory / "inputs.part").rmdir()
        self.publish()
        self.assertFalse((self.directory / "inputs.part").exists())
        self.assertEqual(check(self.lock, self.output), 16)
        self.assertEqual(self.codes(self.publish), ["existing-output"])

    def test_what_a_check_refuses(self):
        self.publish()
        marker = (self.output / "admission.json").read_bytes()
        signature = self.output / "artifacts/bootstrap.tar.sig"

        def replaced_signature():
            signature.unlink()
            shutil.copy(FIXTURE / "stranger/bootstrap.tar.sig", signature)

        def link_to_a_directory():
            (self.directory / "elsewhere").mkdir(exist_ok=True)
            (self.output / "packages/sub").symlink_to(self.directory / "elsewhere")

        def link_in_place_of_a_file():
            file = self.output / "index/core.db"
            shutil.copy(file, self.directory / "core.db")
            file.unlink()
            file.symlink_to(self.directory / "core.db")

        cases = (("a link to a directory", link_to_a_directory, ["unexpected-link"]),
                 ("a link in place of a file", link_in_place_of_a_file, ["unexpected-link"]),
                 ("an extra file", lambda: (self.output / "packages/extra").write_text("x"), ["unexpected-file"]),
                 ("a missing file", (self.output / "index/core.db").unlink, ["invalid-input"]),
                 ("another signature", replaced_signature, ["unbound-proof"]),
                 ("no signature", signature.unlink, ["unbound-proof"]),
                 ("another signature of a package",
                  lambda: next(self.output.glob("packages/app-*.sig")).write_bytes(b"x"), ["unbound-proof"]),
                 ("no JSON", lambda: (self.output / "admission.json").write_text("{"), ["invalid-json"]),
                 ("an empty marker", lambda: (self.output / "admission.json").write_text("{}"), ["unreadable-marker"]))
        for name, damage, codes in cases:
            with self.subTest(name):
                shutil.rmtree(self.output)
                self.publish()
                self.assertEqual((self.output / "admission.json").read_bytes(), marker)
                for file in self.output.rglob("*.*"):
                    self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o444, file.name)
                    file.chmod(0o644)  # they are read-only, so this damage takes an intent
                damage()
                self.assertEqual(self.codes(lambda: check(self.lock, self.output)), codes)

    def test_another_lock(self):
        self.publish()
        value = parse_json(self.data)
        value["recipe"]["revision"] = "git-sha1:" + "3" * 40
        self.assertEqual(self.codes(lambda: check(decode(json.dumps(value).encode()), self.output)), ["other-lock"])

    def test_another_signature_policy_is_not_guessed(self):
        lock = replace(self.lock, verification=replace(self.lock.verification, policy="Optional TrustAll"))
        self.assertEqual(self.codes(lambda: admit(lock, self.store)), ["unsupported-policy"])

    def test_a_damaged_index_leaves_its_packages_unverified(self):
        next(self.store.path(item) for item in objects_of(self.lock) if item.users == ("index:core",)).write_bytes(b"x")
        admission = admit(self.lock, self.store)
        self.assertEqual({item.code for item in admission.findings},
                         {"content-mismatch", "missing-verification-material"})
        self.assertEqual(admission.proofs["artifact:bootstrap"].state, "verified")

    def test_malformed_archives_have_a_code(self):
        """The lock can pin the digest of something that is no archive."""
        paths = {user: self.store.path(item) for item in objects_of(self.lock) for user in item.users}
        for user, code in (("index:core", "unreadable-catalog"), ("image:core/app", "unreadable-archive"),
                           ("build:core/archlinux-keyring", "unreadable-archive")):
            with self.subTest(user):
                value = parse_json(self.data)
                bad = b"no archive" * 100
                for row in (*value["packages"], *value["snapshot"]["indexes"]):
                    name = f"{row['target']}:{row['repository']}/{row['name']}" if "name" in row else \
                        f"index:{row['repository']}"
                    if name == user:
                        row["digest"] = sha256(bad)
                store = Store(self.directory / user.replace("/", "-"))
                for name, path in paths.items():
                    shutil.copyfile(path, store.objects / path.name)
                (store.objects / sha256(bad).partition(":")[2]).write_bytes(bad)
                with unittest.mock.patch("ferox_image.verify.Keyring.check", return_value=(None, "good", "signer")):
                    try:
                        codes = {item.code for item in admit(decode(json.dumps(value).encode()), store).findings}
                    except Refusal as refusal:
                        codes = {item.code for item in refusal.diagnostics}
                self.assertIn(code, codes)

    def test_the_command(self):
        def run(*arguments):
            return subprocess.run([sys.executable, "-B", COMMAND, "--lock", FIXTURE / "inputs.lock.json", *arguments],
                                  capture_output=True, text=True, check=False)

        report = self.directory / "report.json"
        first = run("admit", "--store", self.store.objects.parent, "--output", self.output, "--report", report)
        self.assertEqual((first.returncode, run("check", self.output).returncode), (0, 0))
        self.assertEqual(json.loads(report.read_text())["state"], "admitted")
        next(iter(self.store.objects.iterdir())).unlink()
        second = run("admit", "--store", self.store.objects.parent, "--output", self.directory / "second", "--report",
                     report)
        self.assertEqual((second.returncode, (self.directory / "second").exists()), (1, False))
        self.assertIn("missing", second.stderr)
        self.assertEqual(json.loads(report.read_text())["state"], "refused")


if __name__ == "__main__":
    unittest.main()
