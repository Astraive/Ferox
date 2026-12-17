"""Reproduce the OSB-015 paper cases; this never reads boot or device state."""

import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "docs/architecture/target-contract/examples/osb-015.json"


def classify_origin(receipt):
    """Classify only the explicit synthetic facts; a prompt alone has no provenance."""
    if receipt["checkpoint"] != "complete" or not receipt["restartRunId"]:
        return "unproven"
    selected = receipt["observedBootSource"]
    root = receipt["observedRoot"]
    iso = receipt["attachedLiveIso"]
    target = receipt["recordedInstallTarget"]
    if (
        iso and selected == {"kind": "optical", "id": iso}
        and root["kind"] == "live-overlay" and root["backingId"] == iso
        and root["id"]
    ):
        return "live"
    if (
        target and target["installRunId"] and target["diskId"] and target["rootId"]
        and iso is None and receipt["restartRunId"] != target["installRunId"]
        and selected == {"kind": "disk", "id": target["diskId"]}
        and root == {"kind": "installed-root", "backingId": target["diskId"], "id": target["rootId"]}
    ):
        return "installed"
    return "unproven"


class BootProvenancePaperTests(unittest.TestCase):
    def load_cases(self):
        self.assertTrue(FIXTURE.is_file(), "the paper rubric needs committed examples")
        study = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertIs(study["synthetic"], True)
        self.assertEqual(study["feroxRuntimeEvidence"], "Not run")
        self.assertEqual(study["sourceRevisions"], {
            "matrix": "3ec59500bfb7ba55fa32f438eebaa727ab975e8a",
            "checkpoint": "36c5fec8bd5937682065e81827759c0e7b21289b",
        })
        cases = {case["id"]: case for case in study["cases"]}
        self.assertEqual(len(cases), len(study["cases"]))
        return cases

    def test_all_paper_claims_follow_the_observed_origin(self):
        for case in self.load_cases().values():
            with self.subTest(case=case["id"]):
                observed = classify_origin(case["receipt"])
                if observed == "unproven":
                    verdict = "unproven"
                elif observed == case["claimedOrigin"]:
                    verdict = "supported-by-fixture"
                else:
                    verdict = "rejected"
                self.assertEqual(observed, case["expectedOrigin"])
                self.assertEqual(verdict, case["expectedClaim"])

    def test_reference_live_and_installed_evidence_have_distinct_origins(self):
        cases = self.load_cases()
        for key, origin in (("live-reference", "live"), ("installed-reference", "installed")):
            with self.subTest(case=key):
                case = cases[key]
                self.assertEqual(classify_origin(case["receipt"]), origin)
                self.assertEqual(case["expectedOrigin"], origin)
                self.assertEqual(case["expectedClaim"], "supported-by-fixture")

    def test_iso_selected_after_install_does_not_support_installed_claim(self):
        cases = self.load_cases()
        case = cases["iso-retained"]
        self.assertEqual(
            case["receipt"]["recordedInstallTarget"],
            cases["installed-reference"]["receipt"]["recordedInstallTarget"],
        )
        self.assertEqual(case["claimedOrigin"], "installed")
        self.assertEqual(classify_origin(case["receipt"]), "live")
        self.assertEqual(case["expectedOrigin"], "live")
        self.assertEqual(case["expectedClaim"], "rejected")

    def test_installed_origin_needs_an_identified_distinct_restart(self):
        receipt = self.load_cases()["installed-reference"]["receipt"]
        for restart in (None, receipt["recordedInstallTarget"]["installRunId"]):
            with self.subTest(restart=restart):
                self.assertEqual(classify_origin({**receipt, "restartRunId": restart}), "unproven")

    def test_installed_origin_requires_bound_installer_disk_and_root_identities(self):
        receipt = self.load_cases()["installed-reference"]["receipt"]
        target = receipt["recordedInstallTarget"]
        for absent in ("installRunId", "diskId", "rootId"):
            with self.subTest(absent=absent):
                incomplete = {**target, absent: None}
                ambiguous = {
                    **receipt,
                    "recordedInstallTarget": incomplete,
                    "observedBootSource": {"kind": "disk", "id": incomplete["diskId"]},
                    "observedRoot": {
                        "kind": "installed-root",
                        "backingId": incomplete["diskId"],
                        "id": incomplete["rootId"],
                    },
                }
                self.assertEqual(classify_origin(ambiguous), "unproven")

    def test_an_attached_iso_prevents_installed_credit_even_with_an_observed_disk(self):
        receipt = self.load_cases()["installed-reference"]["receipt"]
        self.assertEqual(classify_origin({**receipt, "attachedLiveIso": "fixture-live-iso"}), "unproven")

    def test_complete_prompt_without_confirmed_root_keeps_origin_unproven(self):
        case = self.load_cases()["root-unconfirmed"]
        self.assertEqual(case["receipt"]["checkpoint"], "complete")
        self.assertEqual(classify_origin(case["receipt"]), "unproven")
        self.assertEqual(case["expectedOrigin"], "unproven")
        self.assertEqual(case["expectedClaim"], "unproven")


if __name__ == "__main__":
    unittest.main()
