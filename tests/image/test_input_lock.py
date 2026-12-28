"""Tests of the build-input lock, its generator and the committed lock."""
from pathlib import Path
import io
import json
import re
import subprocess
import sys
import tarfile
import unittest

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs as root
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import resolve  # noqa: E402
from ferox_image.documents import Refusal, parse_json, sha256  # noqa: E402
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
        self.assertEqual(self.lock.snapshot, resolve.pinned_inputs(inputs)[0])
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

    def test_same_recipe_as_the_checkout(self):
        """After a change of the recipe, make the lock again. The id is git's own, and no commit is part of it."""
        self.assertEqual([(operation.id, operation.path) for operation in self.lock.recipe.operations],
                         [(stage, resolve.RECIPE) for stage in resolve.STAGES])
        self.assertEqual({operation.digest for operation in self.lock.recipe.operations},
                         {sha256((ROOT / resolve.RECIPE).read_bytes())})
        blob = subprocess.run(["git", "hash-object", "--no-filters", ROOT / resolve.RECIPE], check=True,
                              capture_output=True, text=True).stdout.strip()
        self.assertEqual(self.lock.recipe.revision, f"git-sha1:{blob}")

    def test_same_build_requests_as_the_generator(self):
        self.assertEqual(self.lock.requested["build"], tuple(sorted(resolve.BUILD_PACKAGES)))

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

        def artifact(**fields):
            return lambda lock: lock["artifacts"][0].update(fields)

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
            "no bootstrap system": (lambda lock: lock.update(artifacts=[]), "missing-field", "/artifacts"),
            "no operations": (lambda lock: lock["recipe"].update(operations=[]), "missing-field", "/recipe/operations"),
            "no such date": (lambda lock: (lock["snapshot"].update(alias="2026-99-99"),
                                           [index.update(locator=index["locator"].replace("2026/01/02", "2026/99/99"))
                                            for index in lock["snapshot"]["indexes"]]),
                             "invalid-value", "/snapshot/alias"),
            "moving index": (lambda lock: lock["snapshot"]["indexes"][1].update(locator="https://a.invalid/extra.db"),
                             "moving-locator", "/snapshot/indexes/1/locator"),
            "index with the date in a query": (
                lambda lock: lock["snapshot"]["indexes"][1].update(locator="https://a.invalid/latest/x?y=/2026/01/02/"),
                "invalid-value", "/snapshot/indexes/1/locator"),
            "index that leaves its date": (
                lambda lock: lock["snapshot"]["indexes"][1].update(locator="https://a.invalid/2026/01/02/../../x"),
                "invalid-value", "/snapshot/indexes/1/locator"),
            "index with an escape": (
                lambda lock: lock["snapshot"]["indexes"][1].update(locator="https://a.invalid/2026/01/02/%2e%2e/x"),
                "invalid-value", "/snapshot/indexes/1/locator"),
            "latest bootstrap": (artifact(version="latest", locator="https://a.invalid/latest/b"), "invalid-value",
                                 "/artifacts/0/version"),
            "bootstrap release in the host only": (artifact(locator="https://2026.01.01/b"), "moving-locator",
                                                   "/artifacts/0/locator"),
            "bootstrap release in the file name only": (artifact(locator="https://a.invalid/last/b-2026.01.01.tar"),
                                                        "moving-locator", "/artifacts/0/locator"),
            "other artifact": (artifact(role="toolchain"), "unknown-value", "/artifacts/0/role"),
            "packages without signatures": (lambda lock: lock["verification"].update(policy="Never"), "unknown-value",
                                            "/verification/policy"),
            "nothing requested": (lambda lock: lock["requested"].update(image=[]), "missing-field",
                                  "/requested/image"),
            "package without a need": (lambda lock: lock["requested"].update(build=["keyring", "leaf"]),
                                       "unneeded-package", "/packages/2"),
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
                           (b"1e999", "invalid-json"), (b"9" * 5000, "invalid-json"), (b"[]", "wrong-type")):
            with self.subTest(text), self.assertRaises(Refusal) as caught:
                decode(text)
            self.assertEqual(caught.exception.diagnostics[0].code, code)


class PinnedInputsTest(unittest.TestCase):
    """image/inputs.json is checked before it is used."""
    PACKAGES = (("archiso", "1-1"), ("archlinux-keyring", "1-1"), ("app", "1-1"))

    def setUp(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name, version in self.PACKAGES:
                text = (f"%FILENAME%\n{name}.pkg\n\n%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%CSIZE%\n1\n\n"
                        f"%SHA256SUM%\n{'a' * 64}\n\n%ARCH%\nany\n").encode()
                member = tarfile.TarInfo(f"{name}-{version}/desc")
                member.size = len(text)
                archive.addfile(member, io.BytesIO(text))
        self.contents = {"core": stream.getvalue()}
        address = "https://a.invalid/2026.01.01/b"
        self.inputs = {
            "schemaVersion": 1, "architecture": "x86_64",
            "snapshot": {"date": "2026-01-02", "indexes": [{
                "repository": "core", "url": "https://a.invalid/2026/01/02/core.db",
                "sha256": sha256(self.contents["core"]).partition(":")[2]}]},
            "archiso": {"version": "1-1", "filename": "archiso.pkg", "sha256": "a" * 64},
            "bootstrap": {"release": "2026.01.01", "url": address, "signatureUrl": f"{address}.sig",
                          "signingKeyFingerprint": "A" * 40, "sha256": "b" * 64}}

    def make(self):
        return resolve.build_lock(
            self.inputs, self.contents, {"build": ("archiso", "archlinux-keyring"), "image": ("app",)},
            {"build": ["core/archiso", "core/archlinux-keyring"], "image": ["core/app"]},
            {"revision": "git-sha1:" + "1" * 40, "digest": "sha256:" + "2" * 64}, "Required")

    def test_good_inputs(self):
        self.assertEqual([package.key for package in self.make().packages],
                         ["build:core/archiso", "build:core/archlinux-keyring", "image:core/app"])

    def test_each_refusal(self):
        cases = {
            "no bootstrap": (lambda inputs: inputs.pop("bootstrap"), "missing-field", "/bootstrap"),
            "no bootstrap digest": (lambda inputs: inputs["bootstrap"].update(sha256=None), "missing-identity",
                                    "/bootstrap/digest"),
            "other schema": (lambda inputs: inputs.update(schemaVersion=2), "unsupported-schema-version",
                             "/schemaVersion"),
            "true as schema": (lambda inputs: inputs.update(schemaVersion=True), "unsupported-schema-version",
                               "/schemaVersion"),
            "other archiso": (lambda inputs: inputs["archiso"].update(version="2-1"), "conflicting-pin", "/archiso"),
            "changed index": (lambda inputs: self.contents.update(core=self.contents["core"] + b"\0"),
                              "digest-mismatch", "/snapshot/indexes/0/digest"),
        }
        for name, (edit, code, path) in cases.items():
            with self.subTest(name):
                self.setUp()
                edit(self.inputs)
                with self.assertRaises(Refusal) as caught:
                    self.make()
                self.assertEqual([(item.code, item.path) for item in caught.exception.diagnostics], [(code, path)])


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
