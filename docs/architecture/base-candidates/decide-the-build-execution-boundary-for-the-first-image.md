# OSB-007: Builder capability matrix for the first image

Paper study for [OSB-007](https://github.com/Astraive/Ferox/issues/16), dated
2026-12-17 UTC. It uses the [OSB-001 bootstrap comparison](map-the-route-from-empty-staging-to-a-native-root.md)
as merged at Ferox revision `94cde6abe0f78b7bd5d88ec68f4a76a0e8efe729`.
It does not select a distribution, authorize a builder, run a build or establish
Ferox image, boot, installed-system or release support.

## One staging recipe, two execution locations

The common target is an empty x86_64 staging root, its populated native package
database and a native shell without a desktop or network. A shell inside
staging is not a guest login or boot check. For each candidate, freeze the
overlay or variant, native toolchain and keyring, repository snapshot, exact
input hashes and dependency closure before choosing an execution location.
Both locations run that same candidate-specific recipe from a fresh writable
staging root, with no fetching, cross-manager unpacking, skipped package
configuration or weaker trust checks on fallback.

| Candidate recipe | What stays identical in both locations | Input provenance |
| --- | --- | --- |
| Arch, `arch-staging-v1` | Apply the profile overlay, then use native `pacstrap`/`pacman` with the retained local closure to populate the root and pacman database. | The [Archiso v92 package stage](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/archiso/mkarchiso#L348-L377) and its `92-1` packaging revision `eae5a23075bf9100d00155449a22d36c940b3b7e` inform the study. The 2026-12-15 snapshot and independent Arch Boxes seed `v20261215.640028` are pinned in [FND-001's source record](../input-policy/examples/fnd-001.json). The stock upstream package list is not Ferox's input lock. |
| Debian, `debian-staging-v1` | Use native `debootstrap`/`dpkg` with the `minbase` variant, retained trixie inputs and archive keyring to extract and configure the root and populate the dpkg database. | [debootstrap 1.0.141](https://sources.debian.org/src/debootstrap/1.0.141/), [trixie snapshot `20261215T025209Z`](https://snapshot.debian.org/archive/debian/20261215T025209Z/) and Debian 13.8.0 amd64 netinst checksum-list identity. The seed image alone does not establish an offline tool bundle. Digests are recorded in the fixture and pinned OSB-001 record. |

## Required capabilities

| Boundary | Clean isolated Linux builder | Disposable Linux guest |
| --- | --- | --- |
| Filesystem | Clean scratch filesystem of sufficient size; local input mounted read-only. Preserve file modes, symlinks, hard links, required xattrs and device nodes; the staged native shell must be executable. | Same requirements inside the guest. Attach only dedicated inputs and scratch media; preserve metadata at any artifact handoff, do not share personal or unrelated host paths. |
| Ownership | Ability to create and verify the target numeric UID/GID and mode metadata, including root-owned files, without granting general host privileges. Any mapped owner must round-trip to the expected target ownership in the staged result. | Same requirements inside the guest. Guest root or a UID map on its own is not a proof that exported metadata matches the target. |
| Mounts and target execution | Authorized scoped mount setup and teardown for the recipe's required pseudo-filesystems or device views; isolated mount boundary, target execution, no propagation to surrounding host filesystems. Arch's non-root branch requests `pacstrap -N`, not an exemption from mount or UID-map requirements. Debian's pinned [`setup_proc` and target execution helpers](https://sources.debian.org/src/debootstrap/1.0.141/functions/#L1256) show the mount and target boundary; merely returning from a helper is not proof that required mounts worked. | Same recipe capability **inside** the guest. A VM host can be unable to mount for native staging while still being authorized to run a VM, but guest support and required capabilities must be established independently. |
| Native tools and offline input | Matching native bootstrap/package tools and their helpers, archive extraction, mount and target-execution tools, approved keyring, resolved local payload and authenticated metadata. No remote fallback. | Same inputs, recipe and checks. Include the separately pinned native builder tool bundle; a base disk or package cache alone does not provide it. |
| Isolation and authorization | Explicitly authorized execution boundary; clean disposable workspace, with writable staging distinct from retained read-only input. No use of unrelated host state. | Separate guest admission is required; stock lab authorization is not candidate approval. Keep input read-only, guest networking disabled for staging, and discard scratch afterward. |

## Reference and contrasting verdicts

| Case | Arch verdict | Debian verdict |
| --- | --- | --- |
| Reference: native isolated builder and disposable guest each meet all requirements | Both routes are described on paper; prefer the disposable guest for the first-image study, without admitting a builder. | Both routes are described on paper; the guest is a viable proposed alternative only. Debian was not staged or booted. |
| Contrast: return to the same empty target and pinned inputs; the isolated host cannot supply a required mount and no equivalent guest is approved | First differing state is the mount boundary. **Blocked** before native staging. | First differing state is the mount boundary. **Blocked** before native staging. |
| Hypothetical recovery: same denial, but an independently authorized guest supplies the same recipe, pins and all capabilities | Conditional guest fallback, not approval or a build result. | Conditional guest fallback, not approval or a build result. |

The Dot cloud host is a useful example of why the contrast matters. Earlier
preflights found no usable native mount/loop/FUSE route in its restricted
environment and no exposed KVM device. Do not retry via alternate privileges or
weaken the recipe. The already recorded [stock Archiso reference](map-the-route-from-empty-staging-to-a-native-root.md#where-the-arch-observations-end)
used a disposable Arch guest under QEMU software emulation, not a native-host
build. Its stock result does not establish candidate tool or capability
admission, and does not make a Debian run or assign Ferox/KVM acceptance.
For first-image work, **no equivalent approved fallback is recorded here**.

### Repeat the paper comparison

Compare the fixture's pins with the committed OSB-001 input record. Re-run the
following from the repository root with Python. It exercises both reference
locations and the contrast after resetting to the same synthetic baseline for
each candidate. Further cases change one capability or guest condition at a
time; these are paper classifications, not capability probes or build tests.

```python
import json
import subprocess

from pathlib import Path

p = Path("docs/architecture/base-candidates/examples/osb-007.json")
record = json.loads(p.read_text(encoding="utf-8"))
pinned = record["pinnedInputRecord"]
source = p.parent / pinned["path"]
raw = subprocess.check_output(["git", "show", f"{pinned['feroxRevision']}:{source}"])
upstream = json.loads(raw)
assert record["scope"] == upstream["scope"] == "paper-only"
assert record["comparisonTarget"] == upstream["comparisonTarget"]
assert record["decision"] == {"approval": "not-recorded", "liveFallback": "blocked"}

required = record["requiredCapabilities"]
for candidate, recipe in record["recipes"].items():
    assert recipe["approval"] == "not-recorded"
    for key, value in recipe["pins"].items():
        assert upstream["routes"][candidate][key] == value, (candidate, key)

for case in record["cases"]:
    recipe = record["recipes"][case["candidate"]]
    assert case["recipe"] == recipe["id"]
    missing = case.get("missing", [])
    assert set(missing) <= set(required)
    first_missing = next((cap for cap in required if cap in missing), "none")
    fallback = case.get("fallback", {})
    if not missing:
        actual = ["none", {
            "isolated-builder": "isolated-builder-described-only",
            "disposable-guest": "guest-described-only",
        }[case["lane"]]]
    elif (case["lane"] == "isolated-builder" and missing == ["mount"]
          and fallback.get("scenario") == "hypothetical"
          and fallback.get("recipe") == recipe["id"]
          and set(fallback.get("present", ())) == set(required)):
        actual = [first_missing, "guest-fallback-conditional"]
    else:
        actual = [first_missing, "blocked"]
    assert actual == case["expected"], (case["id"], actual)
    print(case["id"], *actual, sep=": ")
```

See the [OSB-007 paper fixture](examples/osb-007.json) for the case inventory.
The `sameInputs` predicate covers the candidate's exact retained bytes,
metadata, keyring, seed and toolchain identities, not just the recipe name.

## Recommendation and review ownership

- **Recommendation as of 2026-12-17 UTC:** Prefer an independently admitted
  disposable Linux guest. Its isolation and disposal are easier to establish,
  at the cost of guest/tool seed maintenance and software-emulation overhead
  where KVM is not available. A clean isolated native builder could be faster
  to iterate when host capabilities and metadata preservation are proven,
  but those privileges and behaviors vary by host.
- **Alternative / dissent:** Keeping an admitted native builder as an optional
  path is reasonable for speed, and Debian's stable input base remains
  plausible. No reviewer dissent or approval is recorded at publication.
- **Reviewer:** An independent planning reviewer should repeat the fixture,
  check the pinned sources and attach a dated decision or hold. The Ferox
  build maintainer owns recording actual builder capabilities and exact
  admitted inputs; the Ferox owner owns the pending builder/base decision.
  Neither a paper route nor a stock reference closes
  [FND-001](https://github.com/Astraive/Ferox/issues/5) or
  [F0](https://github.com/Astraive/Ferox/issues/8).
