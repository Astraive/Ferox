"""Tests of the build-input lock, its generator and the committed lock."""
from pathlib import Path
import json
import re
import sys
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import resolve  # noqa: E402
from ferox_image.documents import Refusal, parse_json  # noqa: E402
from ferox_image.lock import closure, decode, serialize  # noqa: E402

FIXTURE = ROOT / "tests/evidence/fixtures/input-lock.json"


class CommittedLockTest(unittest.TestCase):
    """The lock and the files that the build reads today must not drift apart."""

    def setUp(self):
        self.data = (ROOT / "image/inputs.lock.json").read_bytes()
        self.lock = decode(self.data)

    def test_spelling(self):
        self.assertEqual(serialize(self.lock), self.data)

    def test_same_inputs_as_the_build(self):
        inputs = json.loads((ROOT / "image/inputs.json").read_text())
        self.assertEqual(self.lock.snapshot, resolve.pinned_snapshot(inputs))
        bootstrap, = self.lock.artifacts
        self.assertEqual((bootstrap.version, bootstrap.locator, bootstrap.digest, bootstrap.signature.locator,
                          bootstrap.signature.key),
                         (inputs["bootstrap"]["release"], inputs["bootstrap"]["url"],
                          f"sha256:{inputs['bootstrap']['sha256']}", inputs["bootstrap"]["signatureUrl"],
                          inputs["bootstrap"]["signingKeyFingerprint"]))
        archiso, = (package for package in self.lock.packages if package.key == "build:extra/archiso")
        self.assertEqual((archiso.version, archiso.filename, archiso.digest),
                         (inputs["archiso"]["version"], inputs["archiso"]["filename"],
                          f"sha256:{inputs['archiso']['sha256']}"))

    def test_same_requests_as_the_profile(self):
        lines = (ROOT / "image/profile/packages.x86_64").read_text().splitlines()
        self.assertEqual(self.lock.requested["image"],
                         tuple(sorted(line for line in lines if line and not line.startswith("#"))))
        self.assertIn(f"\nSigLevel = {self.lock.verification.policy}\n",
                      (ROOT / "image/profile/pacman.conf").read_text())

    def test_nothing_is_there_without_a_need(self):
        for target in self.lock.requested:
            self.assertEqual([package for package in self.lock.packages if package.target == target],
                             sorted(closure(self.lock, target), key=lambda package: package.key))


class RefusalTest(unittest.TestCase):
    def refused(self, edit) -> list[tuple[str, str]]:
        value = parse_json(FIXTURE.read_bytes())
        edit(value)
        with self.assertRaises(Refusal) as caught:
            decode(json.dumps(value).encode())
        return [(item.code, item.path) for item in caught.exception.diagnostics]

    def test_each_wrong_field_is_named(self):
        def package(**fields):
            return lambda lock: lock["packages"][3].update(fields)

        cases = {
            "size as text": (package(size="300"), "wrong-type", "/packages/3/size"),
            "true as size": (package(size=True), "wrong-type", "/packages/3/size"),
            "version without release": (package(version="1.0"), "invalid-value", "/packages/3/version"),
            "path as file name": (package(filename="../app"), "invalid-value", "/packages/3/filename"),
            "unknown field": (package(color="red"), "unknown-field", "/packages/3/color"),
            "unknown target": (package(target="host"), "unknown-value", "/packages/3/target"),
            "repository without index": (package(repository="testing"), "unknown-repository", "/packages/3/repository"),
            "other architecture": (package(architecture="aarch64"), "conflicting-architecture",
                                   "/packages/3/architecture"),
            "claimed review": (package(redistribution="approved"), "unsupported-disposition",
                               "/packages/3/redistribution"),
            "two of a name": (lambda lock: lock["packages"].append({**lock["packages"][3], "repository": "extra"}),
                              "conflicting-name", "/packages/7"),
            "request outside the lock": (lambda lock: lock["requested"]["image"].append("vim"), "missing-package",
                                         "/requested/image"),
            "keyring outside the lock": (lambda lock: lock["verification"].update(keyring="other"), "missing-package",
                                         "/verification/keyring"),
            "moving index": (lambda lock: lock["snapshot"]["indexes"][1].update(locator="https://a.invalid/extra.db"),
                             "moving-locator", "/snapshot/indexes/1/locator"),
            "branch as recipe": (lambda lock: lock["recipe"].update(revision="main"), "unsupported-digest-algorithm",
                                 "/recipe/revision"),
            "escaping operation": (lambda lock: lock["recipe"]["operations"][0].update(path="patches/../../x"),
                                   "invalid-value", "/recipe/operations/0/path"),
            "no packages": (lambda lock: lock.update(packages=[]), "missing-field", "/packages"),
            "wrong container": (lambda lock: lock.update(snapshot=[]), "wrong-type", "/snapshot"),
            "true as version": (lambda lock: lock.update(schemaVersion=True), "unsupported-schema-version",
                                "/schemaVersion"),
            "other document": (lambda lock: lock.update(kind="other"), "unknown-kind", "/kind"),
        }
        for name, (edit, code, path) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.refused(edit), [(code, path)])

    def test_every_field_is_reported_at_once(self):
        def edit(lock):
            del lock["recipe"]
            lock["packages"][0]["version"] = 1
            lock["packages"][3]["digest"] = "sha256:1"

        self.assertEqual(self.refused(edit), [("missing-field", "/recipe"), ("wrong-type", "/packages/0/version"),
                                              ("wrong-digest-length", "/packages/3/digest")])

    def test_json_that_readers_disagree_on(self):
        for text, code in ((b'{"kind": 1, "kind": 2}', "duplicate-key"), (b"{", "invalid-json"),
                           (b"NaN", "invalid-json"), (b"\xff", "invalid-json"), (b'"\\ud800"', "invalid-json"),
                           (b"[]", "wrong-type")):
            with self.subTest(text), self.assertRaises(Refusal) as caught:
                decode(text)
            self.assertEqual(caught.exception.diagnostics[0].code, code)


class ProviderTest(unittest.TestCase):
    def test_native_names_and_provided_capabilities(self):
        entries = {"bash": ("core", {"%PROVIDES%": ["sh"]}), "term": ("core", {"%PROVIDES%": ["libterm.so=6-64"]}),
                   "dash": ("core", {})}
        self.assertEqual([resolve.provider("x", need, entries) for need in ("bash>=5", "sh", "libterm.so=6-64")],
                         ["bash", "bash", "term"])
        with self.assertRaisesRegex(Refusal, "missing-package"):
            resolve.provider("x", "zsh", entries)
        entries["dash"] = ("core", {"%PROVIDES%": ["sh"]})
        with self.assertRaisesRegex(Refusal, re.escape("ambiguous-provider") + ".*bash, dash"):
            resolve.provider("x", "sh", entries)


if __name__ == "__main__":
    unittest.main()
