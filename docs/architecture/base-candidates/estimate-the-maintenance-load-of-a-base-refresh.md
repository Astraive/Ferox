# OSB-005: maintenance load of a base refresh

[OSB-005 / #15](https://github.com/Astraive/Ferox/issues/15) ·
[Exact Ferox input revision](https://github.com/Astraive/Ferox/tree/e3c36d3664d75047e5fc713941016c0080aaf184) ·
[Synthetic fixture](examples/osb-005.json)

**2026-12-17 UTC. Paper comparison only.** Each candidate describes the same
x86-64 guest: native Linux kernel, Bash and file tools, with a complete native
dependency set and no network during staging/replay. Paper-eligible means a
reviewer can trace the required work, not that a build or restore is approved,
available or verified.

The merged [OSB-001 bootstrap map](map-the-route-from-empty-staging-to-a-native-root.md)
([`94cde6a`](https://github.com/Astraive/Ferox/commit/94cde6abe0f78b7bd5d88ec68f4a76a0e8efe729))
provides the distinct native staging paths.
The merged [OSB-002 snapshot study](compare-snapshot-recovery-after-a-repository-advances.md)
([`8b655cc`](https://github.com/Astraive/Ferox/commit/8b655cc33edec11b6e54f89ce2c8aad28e2e13a1))
provides the exact-original retention rule and the archived metadata pins.
Neither study observed a full package closure or an actual Ferox restore.

## Refresh and rollback comparison

| Scenario | Arch-derived path | Debian 13 alternative | Work and disposition |
| --- | --- | --- | --- |
| **Routine replacement; old set stays locked.** A proposed new exact captured set differs from the old one. | Start with coherent dated `core` and `extra` plus the scoped offline native tooling. Resolve the replacement closure, rebuild the staged Arch native root and pacman inventory, then regenerate dependent candidate artifacts and receipts. Keep the original `2026-12-15` inputs separate. | Start with an exact `trixie/main` import, its signed Release/index chain and the scoped offline native tooling. Resolve the replacement closure, rebuild the staged Debian native root and dpkg inventory, then regenerate the dependent candidate artifacts and receipts. Keep the original `20261215T025209Z` inputs separate. | **Four work packages in each paper path:** compare and freeze changes; repeat native staging; regenerate dependent outputs; review restoration inputs and evidence. A new lock is a replacement proposal, not rollback. |
| **The historical upstream snapshot disappears; exact old offline copy survives.** | No need to replace the original base. Use the retained original indexes, matching native tooling and package closure. Recreate the old stage and its dependent outputs only if needed. | No need to switch archive imports. Use the retained exact Release/index and native tool and package closure. Recreate the old stage and its dependent outputs only if needed. | **Verify the retained copy and restore inputs first; replay at most two dependent build steps if missing.** No live mirror required. A retained exact output may not need rebuilding, but restore verification still applies. |
| **Now remove the previous binary archive too.** Start from the lost-upstream case above; only the old native package blobs are removed. | Old indexes and package recipes cannot supply the original package payloads. The old staged root, pacman inventory and dependent artifacts cannot be rebuilt as the original from these surviving inputs. | Old signed Release/index and package recipes do not contain the original .deb files. The old staged root, dpkg inventory and dependent artifacts cannot be rebuilt as the original from these surviving inputs. | **Hold the old replay and rollback.** The original binary closure is unavailable *within the case*. Inputs are not outputs: review receipts can be regenerated from independently retained records; an independently identified old output can be preserved, but neither recreates or proves the missing archive. |
| **Control: original upstream bytes are still available.** The local archive is missing, but the same locked historical closure is independently available. | Only refill the exact original indexes and locked package bytes with their existing evidence; then verify the frozen copy before any old-stage replay. | Only refill the exact original import's records and locked package bytes with their existing evidence; then verify the frozen copy before any old-stage replay. | **Refill and verify first.** A current mirror, another dated revision, nearest earlier import or newly built substitute is not the original. |

The two candidates have the same rebuild stages at this scope but different
inputs to reconcile: the covered Arch repository set must stay coherent;
Debian's import identity must be explicit. The Debian study covers the base
archive only and does not resolve separate maintenance channels. The work
packages are stage counts, not elapsed time, staffing estimates, storage
sizes or availability guarantees. A clean rebuild still needs the exact
other inputs from the existing dependency map; a package copy alone is not
a proof of rebuildability.

## Restoration obligations and review roles

- **Build maintainer:** Own the candidate input and output manifests,
  record which outputs depend on changed inputs, preserve exact original
  package/native-tool provenance and check the offline handoff. Record any
  independent outputs separately from dependent old-stage artifacts.
- **Recovery and QA reviewer:** Verify the restoration tuple independently:
  known-good candidate identity, matching installed-state/configuration
  record, available backups for any mutable data, and the isolated restore
  test target. A rebuildable candidate artifact, a retained old artifact
  or a current lock alone does not restore a user's prior system. Record
  separately what can be rebuilt, reused or proven restored.
- **Independent planning reviewer / project owner:** Replay the cases at
  the proposed revision, record a dated scope decision, and keep the
  parent decision open unless separately reviewed. Input authorities and
  all real verification and release decisions retain their existing owners.

## Reproduce the paper result

Start from the fixture's same retained prior set for each candidate. The
lost-upstream case changes one field. Compare it with the missing-binaries
case, which changes only the additional local-archive field. The remaining
controls distinguish refilling an exact original from just finding newer
bytes, and rebuilding an output from recovering state.

```python
import json
from pathlib import Path

p = Path("docs/architecture/base-candidates/examples/osb-005.json")
study = json.loads(p.read_text(encoding="utf-8"))
assert study["synthetic"] and study["reviewOnly"]
for base, graph in study["candidates"].items():
    assert len(set(graph["requiredStages"])) == 4
    for case in study["cases"]:
        s = study["startingState"] | case["changes"]
        if s["originalLock"] != "retained":
            original = "hold-original-identity"
        elif s["priorNativeInputs"] != "retained":
            original = "hold-native-prerequisite"
        elif s["localPriorBinaryArchive"] == "complete-exact":
            original = "exact-local-closure"
        elif s["upstreamPriorBinaryArchive"] == "complete-exact":
            original = "reacquire-exact-original-first"
        else:
            original = "hold-original-binaries-unavailable"

        if original == "exact-local-closure":
            dependent = "can-plan-rebuild"
        elif original == "reacquire-exact-original-first":
            dependent = "hold-until-refill-verified"
        else:
            dependent = "hold-dependent-rebuild"

        rollback = "hold-rollback"
        if dependent == "can-plan-rebuild" and s["rollbackState"] == "retained":
            rollback = "review-restore-preconditions"
        elif s["retainedPriorOutput"] == "independently-pinned":
            rollback = "hold-rollback-existing-output-only"

        result = {
            "originalInputRoute": original,
            "dependentOutputs": dependent,
            "rollback": rollback,
            "independentOutputs": (
                "can-recreate-paper-receipt" if s["independentRecords"] == "retained"
                else "hold-independent-receipt"
            ),
            "replacement": (
                "can-plan-separate-refresh" if s["replacementCapture"] == "separately-pinned"
                else "hold-replacement"
            ),
        }
        assert result == case["expected"], (base, case["id"])
        print(base, case["id"], original, dependent, rollback)
```

**AC1:** The two graphs identify rebuild work, restoration obligations and
review roles. **AC2:** Removing both sources of exact old binaries holds
only dependent original outputs and rollback; an unrelated paper receipt
or existing identified artifact is not the lost input. **AC3:** The
fixture records both prerequisite revisions and ten separate verdicts per
candidate. An independent reviewer approved this study on 17 December 2026
([record](https://github.com/Astraive/Ferox/issues/15#issuecomment-7806954453)).

**Recommendation:** budget a separate original-snapshot retention and
restore review for either route before proposing activation. The alternative
of keeping only the newest lock or a prior output reduces retention work
but does not meet the offline rollback assumption. No formal dissent has
been recorded; the build maintainer owns the work estimate and the project
owner retains the parent base decision. Study by **Sol 6.2 High**. No
build, package download, image, boot, real restore, kernel selection,
support, redistribution or F0 decision was performed.
