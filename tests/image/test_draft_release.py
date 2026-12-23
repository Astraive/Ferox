"""Checks of the draft release script against a stand-in for GitHub's command line tool."""
from importlib import util
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/boot")]

import boot_test  # noqa: E402
import early_boot_test  # noqa: E402
from ferox_image import contents  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

SPEC = util.spec_from_file_location("check_evidence", ROOT / "scripts/check-evidence.py")
CHECK = util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)
# The two machines of the evidence matrix, as a receipt describes them.
MACHINES = [f"x86_64 {emulator}, {machine}, {accelerator}, firmware {name} [{', '.join(files)}], 2 vCPU" for name, (
    emulator, machine, accelerator, *files) in CHECK.matrix_targets(CHECK.MATRIX.read_text(encoding="utf-8")).items()]
VERSION = "0.0.0-test"
# Keeps the releases in a JSON file. It understands only the calls that the script makes.
GH = r'''#!/usr/bin/env python3
import json, os, re, subprocess, sys
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
releases = json.loads(state.read_text())
words = sys.argv[1:]
broken = os.environ.get("FAKE_BROKEN", "")
def option(name):
    return words[words.index(name) + 1] if name in words else None
if words[:2] == ["release", "create"]:
    assert "--draft" in words and "--prerelease" in words
    files = [Path(word) for word in words if word.startswith("/")]
    for path in files:
        (state.parent / "released" / path.name).write_bytes(path.read_bytes())
    releases.append({"id": 900, "tag_name": words[2], "draft": True, "name": option("--title"), "assets": [
        {"name": path.name, "size": path.stat().st_size, "state": "uploaded"} for path in files][broken == "upload":]})
    answer = None
else:
    assert words[0] == "api"
    if broken == "network":
        sys.exit("cannot connect")
    path = next(word for word in words if word.startswith("repos/o/r/releases"))
    number = re.search(r"/(\d+)$", path)
    answer = next(entry for entry in releases if entry["id"] == int(number[1])) if number else releases
    if option("--method") == "DELETE":
        releases.remove(answer)
    if option("--method") == "PATCH":
        fields = dict(words[place + 1].split("=", 1) for place, word in enumerate(words) if word == "-f")
        # Like GitHub, forget the tag of a draft when the change does not repeat it.
        answer |= {"tag_name": "untagged"} | fields
        if broken == "published meanwhile":
            releases[0]["draft"] = False
state.write_text(json.dumps(releases))
if option("--jq"):
    subprocess.run(["jq", "--raw-output", option("--jq")], input=json.dumps(answer), text=True, check=True)
'''


class DraftReleaseTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        for name in ("bin", "image", "sources", "results", "released"):
            (self.path / name).mkdir()
        (self.path / "bin/gh").write_text(GH)
        (self.path / "bin/gh").chmod(0o755)
        iso = self.path / f"image/ferox-{VERSION}-x86_64.iso"
        iso.write_bytes(b"image")
        for name in ("packages.lock.json", "licenses.txt"):
            (self.path / "image" / name).write_text(name)
        for name in ("SOURCES.json", "ferox-sources-1.tar"):
            (self.path / "sources" / name).write_text(name)
        digest = hashlib.sha256(b"image").hexdigest()
        (self.path / "image/SHA256SUMS").write_text(f"{digest}  {iso.name}\n")
        revision = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        contents.write({"kind": "ferox-image-contents", "schemaVersion": 1, "root": {"paths": {}},
                        "image": {"digest": f"sha256:{digest}"}}, self.path / "image/contents.json.gz")

        def listed(name):
            file = self.path / "image" / name
            return {"filename": name, "sha256": hashlib.sha256(file.read_bytes()).hexdigest(), "sizeBytes": file.stat().st_size}
        (self.path / "image/build-receipt.json").write_text(json.dumps({
            "schemaVersion": 2, "kind": "ferox-image-build", "status": "prototype", "architecture": "x86_64", "firmware": ["bios"],
            "image": listed(iso.name), "packageLock": listed("packages.lock.json"), "contents": listed("contents.json.gz"),
            "source": {"revision": revision, "modified": False}, "inputs": {"lock": {
                "identity": decode((ROOT / "image/inputs.lock.json").read_bytes()).identity}}}))
        procedures = [{"id": boot_test.PROCEDURE, "revision": boot_test.procedure_revision()}] * 219
        procedures += [{"id": early_boot_test.PROCEDURE[0], "revision": early_boot_test.procedure_revision()}] * 11
        for number, procedure in enumerate(procedures):
            (self.path / f"results/{number}-receipt.json").write_text(json.dumps({
                "source": {"revision": revision}, "observation": {"verdict": "Pass", "limitations": ["A stand-in."]},
                "target": {"id": "x", "modality": "vm", "configuration": MACHINES[number % 2]}, "subject": {"kind": "image", "sha256": digest},
                "procedure": procedure}))

    def draft(self, releases, broken=""):
        state = self.path / "state.json"
        state.write_text(json.dumps(releases))
        result = subprocess.run(
            ["bash", ROOT / "scripts/draft-release.sh", VERSION, *(self.path / name for name in ("image", "sources", "results"))],
            cwd=ROOT, capture_output=True, text=True, check=False, env=os.environ | {
                "PATH": f"{self.path / 'bin'}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r",
                "FAKE_STATE": str(state), "FAKE_BROKEN": broken})
        return result, json.loads(state.read_text())

    def release(self, number, draft, tag=f"v{VERSION}"):
        return {"id": number, "tag_name": tag, "draft": draft, "name": "older", "assets": []}

    def test_a_new_draft_replaces_the_older_one_only(self):
        other = self.release(2, False, "v0.0.0-other")
        result, releases = self.draft([self.release(1, True), other])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([entry["id"] for entry in releases], [2, 900])
        self.assertTrue(releases[1]["draft"])
        self.assertEqual((releases[1]["name"], releases[1]["tag_name"]), (f"Ferox {VERSION}", f"v{VERSION}"))
        self.assertEqual(sorted(asset["name"] for asset in releases[1]["assets"]), [
            "SHA256SUMS", "SOURCES.json", "build-receipt.json", "contents.json.gz", f"ferox-{VERSION}-x86_64.iso",
            "ferox-sources-1.tar", "licenses.txt", "packages.lock.json", "test-receipts.tar.gz"])
        # What someone downloads has to be enough for the check that the guide names.
        released = self.path / "released"
        subprocess.run(["sha256sum", "--check", "--quiet", "SHA256SUMS"], cwd=released, check=True)
        verify = subprocess.run([sys.executable, "-I", "-B", ROOT / "scripts/image-contents.py", "verify", released],
                                capture_output=True, text=True, check=False)
        self.assertEqual(verify.returncode, 0, verify.stderr)

    def test_a_published_release_is_left_alone(self):
        before = [self.release(1, True), self.release(2, False)]
        result, releases = self.draft(before)
        self.assertIn("already published", result.stderr)
        self.assertEqual((result.returncode, releases), (1, before))

    def test_an_unanswered_look_up_stops_it(self):
        result, releases = self.draft([], broken="network")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(releases, [])

    def test_an_incomplete_upload_keeps_the_older_draft(self):
        result, releases = self.draft([self.release(1, True)], broken="upload")
        self.assertIn("incomplete", result.stderr)
        self.assertEqual([entry["name"] for entry in releases], ["older", f"INCOMPLETE Ferox {VERSION}"])

    def test_an_older_draft_that_was_just_published_stays(self):
        result, releases = self.draft([self.release(1, True)], broken="published meanwhile")
        self.assertIn("release 1 is no longer a draft", result.stderr)
        self.assertEqual([(entry["id"], entry["draft"]) for entry in releases], [(1, False), (900, True)])

    def test_a_receipt_for_another_iso_stops_it(self):
        receipt = self.path / "results/3-receipt.json"
        receipt.write_text(receipt.read_text().replace('"sha256": "', '"sha256": "0'))
        result, releases = self.draft([])
        self.assertIn("other-image", result.stderr)
        self.assertIn("3-receipt.json", result.stderr)
        self.assertEqual(releases, [])

    def test_a_build_with_local_changes_or_without_a_commit_stops_it(self):
        receipt = self.path / "image/build-receipt.json"
        built = json.loads(receipt.read_text())
        for source in ({**built["source"], "modified": True}, {"revision": built["source"]["revision"]}):
            receipt.write_text(json.dumps({**built, "source": source}))
            result, releases = self.draft([])
            self.assertIn("unknown-source", result.stderr)
            self.assertEqual((result.returncode, releases), (1, []))

    def test_a_failed_receipt_stops_it(self):
        receipt = self.path / "results/3-receipt.json"
        receipt.write_text(receipt.read_text().replace('"Pass"', '"Fail"'))
        result, releases = self.draft([])
        self.assertIn("3-receipt.json is not a Pass", result.stderr)
        self.assertEqual(releases, [])


if __name__ == "__main__":
    unittest.main()
