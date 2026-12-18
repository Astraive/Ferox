"""Offline consistency checks for the FND-001 upstream-source evidence."""

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
REPLAY = ROOT / "docs/architecture/input-policy/examples/fnd-001-source-replays.json"
POLICY = ROOT / "docs/architecture/image-input-policy.md"


class SourceReplayEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads(REPLAY.read_text(encoding="utf-8")) if REPLAY.exists() else {}

    def test_policy_links_the_source_evidence(self):
        self.assertIn("input-policy/examples/fnd-001-source-replays.json", POLICY.read_text(encoding="utf-8"))

    def test_source_replay_records_do_not_cover_the_package_closure(self):
        self.assertEqual(self.record.get("schemaVersion"), 1)
        self.assertEqual(self.record.get("ticket"), "FND-001")
        self.assertEqual(self.record.get("evidenceScope"), "upstream-source-checksum-replay")
        self.assertIs(self.record.get("reviewOnly"), True)
        self.assertEqual(
            {row["package"]["name"]: row["package"]["version"] for row in self.record["packages"]},
            {"systemd": "262.2-1", "pam": "1.7.3-1", "libseccomp": "2.6.2-1"},
        )
        self.assertEqual(len(self.record["packages"]), 3)
        self.assertEqual(self.record["remaining"], {
            "fullPackageAndSourceClosure": "unverified",
            "repositoryIndexAuthentication": "unverified",
            "redistribution": "pending-review",
            "inputDecision": "pending-acceptance",
        })

    def test_each_public_package_is_bound_to_its_immutable_recipe(self):
        self.assertTrue(self.record.get("packages"), "source replay rows missing")
        for row in self.record["packages"]:
            package, recipe = row["package"], row["recipe"]
            with self.subTest(package=package["name"]):
                self.assertEqual(package["architecture"], "x86_64")
                expected_name = f'{package["name"]}-{package["version"]}-x86_64.pkg.tar.zst'
                self.assertTrue(package["url"].startswith("https://archive.archlinux.org/"))
                self.assertTrue(package["url"].endswith("/" + expected_name))
                self.assertRegex(package["sha256"], r"^[0-9a-f]{64}$")
                self.assertRegex(recipe["revision"], r"^[0-9a-f]{40}$")
                self.assertTrue(recipe["url"].startswith("https://gitlab.archlinux.org/archlinux/packaging/packages/"))
                self.assertTrue(recipe["url"].endswith(f'/blob/{recipe["revision"]}/PKGBUILD'))
                self.assertRegex(recipe["sha256"], r"^[0-9a-f]{64}$")
                self.assertEqual(package["buildInfoRecipeSha256"], recipe["sha256"])
                self.assertEqual(package["freshDetachedSignatureVerification"], "not-run")
                self.assertEqual(package["admission"], "not-evaluated")

    def test_both_reconstructions_match_the_exact_recipe_not_the_provider_tar(self):
        self.assertTrue(self.record.get("packages"), "source replay rows missing")
        for row in self.record["packages"]:
            with self.subTest(package=row["package"]["name"]):
                upstream = row["upstream"]
                self.assertRegex(upstream["tagObject"], r"^[0-9a-f]{40}$")
                self.assertRegex(upstream["peeledCommit"], r"^[0-9a-f]{40}$")
                self.assertTrue(upstream["tagObjectUrl"].startswith("https://api.github.com/repos/"))
                self.assertTrue(upstream["tagObjectUrl"].endswith("/" + upstream["tagObject"]))
                name = row["package"]["name"]
                if name == "libseccomp":
                    self.assertEqual(upstream["freshTagVerification"], "provider-reported-valid-only")
                    self.assertIsNone(upstream["freshVerifiedPrimaryFingerprint"])
                else:
                    self.assertEqual(upstream["freshTagVerification"], "verified-with-recipe-pinned-certificate")
                    self.assertRegex(upstream["freshVerifiedPrimaryFingerprint"], r"^[0-9A-F]{40}$")
                expected = row["recipe"]["expectedUpstreamArchiveDigests"]
                self.assertEqual(set(expected), {
                    "systemd": {"sha512"},
                    "pam": {"blake2b512"},
                    "libseccomp": {"sha256", "blake2b512"},
                }[name])
                observations = row["reconstructions"]
                self.assertEqual([item["selector"] for item in observations], ["commit", "tag"])
                self.assertTrue(observations[0]["url"].endswith("/" + upstream["peeledCommit"]))
                self.assertTrue(observations[1]["url"].endswith("/refs/tags/" + upstream["tag"]))
                self.assertEqual(observations[0]["sha256"], observations[1]["sha256"])
                self.assertEqual(observations[0]["bytes"], observations[1]["bytes"])
                self.assertGreater(observations[0]["bytes"], 0)
                for item in observations:
                    self.assertTrue(item["url"].startswith("https://codeload.github.com/"))
                    self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                    self.assertEqual(item["recipeDigests"], expected)
                    for algorithm, digest in item["recipeDigests"].items():
                        width = {"sha256": 64, "sha512": 128, "blake2b512": 128}[algorithm]
                        self.assertRegex(digest, rf"^[0-9a-f]{{{width}}}$")
                    if "sha256" in expected:
                        self.assertEqual(item["sha256"], expected["sha256"])
