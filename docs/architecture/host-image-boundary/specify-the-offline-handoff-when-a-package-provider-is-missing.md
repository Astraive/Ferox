# Offline handoff for a complete native plan

Paper contract for [OSB-019 #25](https://github.com/Astraive/Ferox/issues/25).
Ferox decides what enters the host image and what effects are allowed.
Scud can propose a resolved plan; the native manager for the builder's root
owns its inventory and package records. The proposal cannot admit inputs,
change host policy, or transfer ownership from an isolated root. This is not
a Scud interface, package transaction, build result, or F0 approval.

## Freeze inputs before assembly

1. **Bind the reviewed plan.** Record a plan revision, intended native
   build root, inventory baseline, architecture, Ferox policy revision,
   and allowed effects. Record every selected package and provider by
   ecosystem, name, pinned version, architecture, trusted source snapshot,
   and byte digest, along with its dependency edges. A provider name or
   compatible version alone is not a pinned object. The builder checks the
   plan against the reviewed record instead of resolving alternatives.
2. **Check the complete local closure before staging.** Start with the
   selected roots and follow their frozen dependencies. Confirm a
   matching local verification receipt for every required object, bound to
   its identity, trusted source snapshot, and digest. A local filename,
   unchecked copy, foreign-root package, or cached object from another
   source does not satisfy a missing receipt. Do not infer zero effects or
   change the target if the reviewed record is incomplete.
3. **Report the handoff decision.** If all inputs match, the paper plan is
   complete for offline assembly: no online resolution is needed. This
   does not authorize staging. Otherwise return the unresolved input
   identity and reason, and stop **before staging**. No partial stage,
   substitute, fetch, or network resolver fallback. Acquisition or
   re-resolution belongs outside assembly in a separately authorized
   preparation step. Any replacement or changed binding needs a new
   reviewed plan; an exact verified refill can be checked again against
   the reviewed revision.

## Controlled comparison

Both cases start at the same empty synthetic native build root, policy and
inventory revision. The pinned plan has one requested package and its
selected dependency provider. There is no approval to stage packages in
this study, and all actual operations are **Not run**.

| Case | Local evidence at handoff | Required paper disposition |
| --- | --- | --- |
| Reference | Exact verified local receipts cover the requested package and its required provider. | Complete offline handoff; no online resolution needed; no staging performed. |
| Contrast | Remove only the required provider's local receipt and object. The pinned plan, dependency edge, remaining verified object and target stay unchanged. | Record the exact unresolved provider and stop before staging; do not remove it from the plan or try to replace it during assembly. |

A missing local object or verification receipt deliberately holds an
otherwise plausible plan. The up-front work to freeze closure and keep a
verified local cache can take more space and preparation. In return,
builder inputs cannot drift based on network availability or provider
order. Keeping the solve in preparation rather than assembly preserves
Scud's role without delegating Ferox's policy choices. Ferox maintainers
own the eventual native source/refresh and effect policy; Scud maintainers
own a future resolver handoff design within that boundary. Neither is
decided here.

**Review record:** Sol 6.2 High prepared the proposed paper comparison.
An independent planning reviewer approved it on 17 December 2026
([review](https://github.com/Astraive/Ferox/pull/279#issuecomment-7811057224)).
Classifying the reference as complete is not independent sign-off or
authorization to stage, build, release, or advance F0.

## Reproduce the paper verdicts

From the repository root, run the Python 3 block below with Git available.
The [fixture](examples/osb-019.json) describes a frozen synthetic native
closure and local receipt assertions, not package files or signature
evidence. Its SHA-256 values label fictional bytes. The Git checks verify
the immutable document inputs; the classifier never opens a package
manager, fetches anything, or writes a staged image.

Both required cases use `synthetic-native-plan-r3` in
`synthetic-builder-B`. The contrast removes only
`native:paper-terminal@T4` and its receipt from local availability; the
selected provider and dependency edge remain in the plan. The resulting
diagnostic includes the required identity from that original plan. The
four controls distinguish a receipt without an object, unverified bytes,
a changed snapshot, and a changed digest.

```python
import json
import subprocess
from copy import deepcopy
from pathlib import Path

fixture = Path("docs/architecture/host-image-boundary/examples/osb-019.json")
study = json.loads(fixture.read_text(encoding="utf-8"))
assert study["studyId"] == "OSB-019" and study["syntheticOnly"] is True
for pin in study["inputRevisions"].values():
    subprocess.run(["git", "merge-base", "--is-ancestor", pin["commit"], "HEAD"],
                   check=True)
    blob = subprocess.check_output(
        ["git", "rev-parse", f"{pin['commit']}:{pin['path']}"], text=True
    )
    assert blob.strip() == pin["blob"], pin

plan = study["plan"]
assert plan["approvedToStage"] is False
binding = {
    "revision": "synthetic-native-plan-r3",
    "root": "synthetic-builder-B",
    "inventory": "synthetic-empty-B0",
    "hostPolicy": "synthetic-policy-P7",
    "architecture": "x86_64",
}
assert {key: plan[key] for key in binding} == binding
before = json.dumps(plan, sort_keys=True)

def classify(plan, local):
    needed, unresolved = set(), []
    pending = list(plan["requestedInputs"])
    while pending:
        key = pending.pop()
        if key in needed:
            continue
        needed.add(key)
        entry = plan["inputs"].get(key)
        receipt = local.get(key)
        if entry is None:
            unresolved.append({"input": key, "reason": "missing-frozen-input"})
            continue
        pending.extend(entry["requires"])
        if receipt is None or receipt.get("present") is not True:
            reason = "missing-local-object"
        elif receipt.get("identity") != entry["identity"]:
            reason = "identity-mismatch"
        elif receipt.get("digestVerified") is not True:
            reason = "unverified-local-object"
        else:
            continue
        unresolved.append({"input": key, "reason": reason})
    return {
        "handoff": "hold-before-staging" if unresolved else "complete-offline",
        "onlineResolution": "forbidden" if unresolved else "not-needed",
        "unresolved": unresolved,
    }

for case in study["cases"]:
    local = deepcopy(study["referenceLocalReceipts"])
    for key in case["dropLocalObjects"]:
        del local[key]
    for key, changes in case["changeLocalReceipt"].items():
        local[key].update(changes)
    if case["case"] == "contrast-required-provider-missing":
        unchanged = deepcopy(study["referenceLocalReceipts"])
        del unchanged["native:paper-terminal@T4"]
        assert local == unchanged
    result = classify(plan, local)
    assert result == case["expected"], (case["case"], result)
    assert json.dumps(plan, sort_keys=True) == before
    print(case["case"], plan["revision"],
          result["handoff"], result["onlineResolution"])
    for gap in result["unresolved"]:
        identity = plan["inputs"].get(gap["input"], {}).get("identity")
        print(gap["input"], gap["reason"], identity)
```

For AC1, the reference yields `complete-offline` and `not-needed`.
For AC2, the contrast yields `hold-before-staging` and reports
`native:paper-terminal@T4` as `missing-local-object`. The unchanged plan,
exact input pins, and separate reference and contrasting verdicts are the
replay evidence for AC3. The outputs do not certify an actual offline
builder or apply receipt.

## Immutable sources

- [OSB-017 at its exact merge](https://github.com/Astraive/Ferox/blob/75a1289f7c5c478ea54f9086ff2a91493699c096/docs/architecture/host-image-boundary/assign-ownership-for-build-root-and-live-root-package-records.md):
  exact host admission and separate root ownership.
- [FND-003 contract at its exact merge](https://github.com/Astraive/Ferox/blob/ea2075ca5a7ea7dff82e43c05d944bb93c8eca8e/docs/architecture/host-package-transaction-boundary.md):
  preview without host writes, immutable plan bindings and separate
  authorization for effects.
- [Product composition](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/product/vision.md#42-composition-rules)
  and [ecosystem boundaries](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/architecture/ecosystem-architecture.md#boundaries):
  use reviewed native artifacts for the host, without adopting matching
  names from another ecosystem.
