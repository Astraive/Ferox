# Separate package installation from first-start activation

Paper study for [OSB-018 #24](https://github.com/Astraive/Ferox/issues/24).
An approved native dependency can supply an optional service unit without
authorizing the host to enable or start it. Only Ferox sets host policy;
a resolver proposal, a native package receipt, or a unit file grants no
activation consent. No build, package transaction, service operation, or
milestone sign-off is part of this study.

## Pinned design inputs

- [Composition rules at `0b51936`](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/product/vision.md#42-composition-rules):
  keep installation, activation and service startup separate.
- [Ecosystem boundaries at `0b51936`](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/architecture/ecosystem-architecture.md#boundaries):
  keep the host inclusion decision separate from a resolver's proposal.
- [FND-003 paper contract at `ea2075c`](https://github.com/Astraive/Ferox/blob/ea2075ca5a7ea7dff82e43c05d944bb93c8eca8e/docs/architecture/host-package-transaction-boundary.md):
  installation, activation and service effects require distinct evidence
  and approved scope.
- [OSB-017 paper study at `75a1289`](https://github.com/Astraive/Ferox/blob/75a1289f7c5c478ea54f9086ff2a91493699c096/docs/architecture/host-image-boundary/assign-ownership-for-build-root-and-live-root-package-records.md):
  the native inventory establishes ownership for a particular root and
  artifact. Build-root evidence does not establish live-root state.

## Service activation state table

Both cases begin with the same hypothetical offline candidate image,
the same host decision admitting a native dependency, and the same
matching native receipt for the staged package and its optional unit.
The fixture supplies separate staged configuration evidence that the
unit is disabled. No live service observation is supplied.

| Case | Package in staged native inventory | Unit enablement in staged configuration | Running in booted target | Separately approved effects | Paper verdict |
| --- | --- | --- | --- | --- | --- |
| Reference | Installed; exact dependency and owned unit match the installation receipt | Disabled; enabled state comes from the separate configuration record, not the package receipt | Not run | Install and explicitly enable in the staged image; a distinct first-start request is eligible only in its approved live target and is not an image effect | Package, enabled and running are independent. Planned effects are not observations. |
| Contrast | Same installed package and unit, same receipt | Disabled, unchanged | Not run | Install only. No enable, first-start, or queued activation | Missing activation consent excludes startup; it does not undo the package receipt. |

Bind any approval to the exact unit, intended root and effect. A grant
for enablement is not a grant for a separate start operation, and a
first-start grant does not imply enablement. Startup is not queued by the
installer. In a real design, if enabling the unit causes unattended
activation on a later boot, that consequence needs explicit policy and
approval; hold the enablement if it cannot be kept within the reviewed
effects. Likewise, hold any native package or adapter whose incidental
hooks cannot stay within scope. Do not infer a stopped or running service from an offline
root, an enabled flag, or any old host process.

This separation adds a configuration record and explicit effect review,
but keeps a convenience dependency from silently selecting startup
policy. An implementation must still define its enforceable hook
boundary and evidence for a distinct live apply. Ferox's FND-003 owner
retains those decisions; changing the dependency or its policy needs
separate review. Paper author: Sol 6.2 High. An independent
planning reviewer approved it on 17 December 2026
([review](https://github.com/Astraive/Ferox/pull/278#issuecomment-7810924427)).

## Reproduce the paper verdicts

Use Python 3 and Git from the repository root. The
[synthetic fixture](examples/osb-018.json) defines the exact input blobs,
the common package/configuration observations, and the grants.
The reference and contrast differ only in the granted effects; no
unobserved guest state is filled in. The additional rows distinguish an
enable-only grant, a first-start-only grant, and grants addressed to a
different root or unit. This replay checks the stated paper model, not
the behavior of any package manager or service manager.

```python
import json
import subprocess
from pathlib import Path

fixture = Path("docs/architecture/host-image-boundary/examples/osb-018.json")
study = json.loads(fixture.read_text(encoding="utf-8"))
assert study["studyId"] == "OSB-018" and study["syntheticOnly"] is True
assert study["fixtureRevision"] == "osb-018-paper-v1"

for pin in study["inputRevisions"].values():
    commit, path = pin["commit"], pin["path"]
    subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], check=True)
    actual = subprocess.check_output(["git", "rev-parse", f"{commit}:{path}"], text=True)
    assert actual.strip() == pin["blob"], (commit, path)

base = study["sharedBaseline"]
unit = base["unit"]
assert base["stagedRoot"] != base["liveRoot"]
assert base["dependencyOf"] != base["hostAdmittedDependency"]
assert base["nativeReceipt"] == {
    "authority": "native-manager",
    "root": base["stagedRoot"],
    "artifact": base["hostAdmittedDependency"],
    "ownedUnit": unit,
}
config = base["enablementRecord"]
assert (config["authority"], config["root"], config["unit"]) == (
    "staged-configuration", base["stagedRoot"], unit
)
assert base["liveObservation"] is None

records = study["grantRecords"]
enable_scope = {"effect": "enable", "root": base["stagedRoot"], "unit": unit}
start_scope = {"effect": "first-start", "root": base["liveRoot"], "unit": unit}

def classify(keys):
    grants = [records[key] for key in keys]
    enable = enable_scope in grants
    start = start_scope in grants
    wrong_first_start = any(grant["effect"] == "first-start" and grant != start_scope
                            for grant in grants)
    verdict = "separate-scopes" if start else (
        "startup-excluded-scope-mismatch" if wrong_first_start
        else "startup-excluded-no-consent"
    )
    return {
        "package": "installed",
        "unit": "present",
        "enabled": config["state"],
        "running": "Not run",
        "approvedImageEffects": ["install", "enable"] if enable else ["install"],
        "separateLiveEligibility": "approved-for-later-live-apply" if start else "not-approved",
        "queuedStartup": False,
        "verdict": verdict,
    }

cases = {case["id"]: case for case in study["cases"]}
assert len(cases) == len(study["cases"]) == 5
assert cases["reference"]["grants"] and not cases["contrast-no-activation-consent"]["grants"]
for name, case in cases.items():
    actual = classify(case["grants"])
    assert actual == case["expected"], (name, actual, case["expected"])
    assert "first-start" not in actual["approvedImageEffects"], name
    print(f"{name}: {actual['verdict']}")
```

The real target remains **Not run**. Do not use these verdicts as proof
of startup, a protected installer hook path, or accepted host policy.
