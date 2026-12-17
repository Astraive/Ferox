# OSB-008: distinguish locator changes from reviewed input changes

**Recommendation, not sign-off.** This paper comparison for [OSB-008](https://github.com/Astraive/Ferox/issues/17) asks whether a new retrieval location still supplies the same reviewed input. It does not select a base, approve any bytes, or run a build. [FND-001](https://github.com/Astraive/Ferox/issues/5) retains the base and image-input decision.

## Freeze the starting conditions

Use the same x86-64 minimum target for both candidates: an empty staging root, native kernel and local shell, native dependency resolution, no desktop, and no network during replay. The selected object is one build-time utility, not the package closure or a shipped payload. For the paper reference only, assume an existing approval for the selected input and a verified closure; the cited studies do not establish either one in production. Mirror retrieval would happen before offline replay; the example locators are synthetic and must not be fetched.

| Candidate | Date/epoch and architecture-specific package index | Selected utility and archived package SHA-256 | Unchanged source identity in the reference |
| --- | --- | --- | --- |
| Arch-derived | `2026-12-15`, `extra/os/x86_64/extra.db` | `archiso-92-1-any.pkg.tar.zst` · `a79f7a3a3032295e9d041c759e47ee4324166aa4c1cf19a4c3e5550ade5312e2` | Archiso v92 commit `8e3ead17e1e5cfde503534d23be918b8787d3dd3`; packaging commit `eae5a23075bf9100d00155449a22d36c940b3b7e` |
| Debian 13 alternative | `20261215T025209Z`, `dists/trixie/main/binary-amd64/Packages.xz` | `debootstrap_1.0.141_all.deb` · `8c02cb8ad712eb67afb0d23fab175c562804cc97eda70b70cb0f3bc2a21732d7` | `debootstrap_1.0.141.dsc` · `165df822ce7d0d1958b1a04d21dd62d5577bc8f050cbee2b82df6c8428ea9e61`; retain descriptor-referenced source and packaging |

The pinned [OSB-002 snapshot evidence](https://github.com/Astraive/Ferox/blob/8b655cc33edec11b6e54f89ce2c8aad28e2e13a1/docs/architecture/base-candidates/examples/osb-002.json) provides the frozen repository epochs and exact index digests. The pinned [OSB-004 redistribution worksheet](https://github.com/Astraive/Ferox/blob/a1d4ccceda80d741354ab8c8fa3607b830530354/docs/architecture/base-candidates/examples/osb-004.json) provides both selected package digests, source anchors and build-host-only scope. The [FND-001 recommendation](https://github.com/Astraive/Ferox/blob/9441222c5b468829a8dbf1f0ad19a22d6e89bf99/docs/architecture/image-input-policy.md) distinguishes exact source, package identity, trust and redistribution records; it does not approve these inputs.

## Input-change decision table

Restart from the same baseline for each row. “Verified” below is a fixture premise, not an observation of a real mirror or signature. The fixture revision labels name the assumed reviewed inputs, not actual Ferox releases.

| Candidate and frozen input | Case | First differing evidence | Verdict |
| --- | --- | --- | --- |
| Arch · `arch-input/v1` | Reference: verified mirror move | Locator only; bytes, immutable source/packaging pins, index, authorization and use unchanged | Locator correction. Retain `arch-input/v1`; review and append the retrieval locator receipt. |
| Arch · `arch-input/v1` | Contrast: same name/version, replacement | Source pin and package checksum differ | Hold. Require a new reviewed input revision before use. |
| Arch · `arch-input/v1` | Control: new locator, equality only claimed | Retrieved bytes/authentication not verified | Hold. Retain frozen record; get exact-byte and trust evidence before changing the locator receipt. |
| Arch · `arch-input/v1` | Control: matched bytes with changed trust | Trust policy differs even though package checksum matches | Hold for security review. Do not treat as a locator correction. |
| Debian · `debian-input/v1` | Reference: verified mirror move | Locator only; bytes, immutable source/packaging pins, index, authorization and use unchanged | Locator correction. Retain `debian-input/v1`; review and append the retrieval locator receipt. |
| Debian · `debian-input/v1` | Contrast: same name/version, replacement | Source pin and package checksum differ | Hold. Require a new reviewed input revision before use. |
| Debian · `debian-input/v1` | Control: new locator, equality only claimed | Retrieved bytes/authentication not verified | Hold. Retain frozen record; get exact-byte and trust evidence before changing the locator receipt. |
| Debian · `debian-input/v1` | Control: matched bytes with changed trust | Trust policy differs even though package checksum matches | Hold for security review. Do not treat as a locator correction. |

For an actual locator correction, the fetch receipt names the old and new address, observed byte digest, unchanged frozen index and trust-policy identities, verifier and check time. It supplements rather than overwrites the reviewed record, including the approved use and any grant or notice conditions. If rights, grant or use changes or is uncertain, hold for distribution/licensing review even if the package hash matches. If binary identity or source/packaging changes, review the new exact input, dependency closure, correspondence and rights before permitting use; a familiar filename or version does not preserve approval. An unreachable snapshot is not permission to switch to a rolling mirror or a different suite.

## Review and ownership

- Prepared by **Sol 6.2 High** on 2026-12-17 UTC. Independent planning reviewer, dated finding and dissent: **pending**; no dissent was assessed by this worksheet. Record those explicitly on the review.
- The build maintainer owns source/package equivalence and the new revision proposal if input identity changes. The security reviewer owns keyring, metadata and signature policy. The distribution/licensing reviewer owns use, notices and corresponding-source disposition.
- A verified locator correction maintains availability without redoing content review, but still requires a traceable fetch and unchanged trust and rights. A genuinely new revision costs closure verification and review, but prevents silent substitution under a familiar version. [FND-001](https://github.com/Astraive/Ferox/issues/5) owns any remaining policy decision. No package, build, boot, redistribution, or [F0](https://github.com/Astraive/Ferox/issues/8) acceptance is asserted.

## Reproduce the paper classifications

From a Ferox checkout containing the full pinned revisions, run the command below. It compares the [fixture](examples/osb-008.json) against the cited Git blobs, then independently evaluates each case from its unchanged baseline. It reads local Git objects and the fixture only; it does not resolve or fetch a locator.

```sh
python3 - <<'PY'
import json
from pathlib import Path
import subprocess

fixture = Path("docs/architecture/base-candidates/examples/osb-008.json")
study = json.loads(fixture.read_text(encoding="utf-8"))
assert study["ticket"] == "OSB-008" and study["comparisonTarget"]["build"] == "not-run"

def git(*args):
    return subprocess.check_output(["git", *args], text=True)

anchors = {}
for ref in study["sources"]:
    spec = f'{ref["commit"]}:{ref["path"]}'
    assert git("rev-parse", spec).strip() == ref["blob"], spec
    if ref["ticket"].startswith("OSB-"):
        anchors[ref["ticket"]] = json.loads(git("show", spec))

snapshot = anchors["OSB-002"]["candidates"]
worksheet = {row["id"]: row for row in anchors["OSB-004"]["bases"]}
baseline = study["baseline"]
assert set(baseline) == set(snapshot) == set(worksheet) == {"arch", "debian"}
for base, prior in baseline.items():
    row = worksheet[base]
    pins = snapshot[base]
    tool = next(item for item in row["inputs"] if item["role"] == "build-utility")
    source = next(item for item in row["inputs"] if item["role"] == "source")
    index = next(item for item in row["indexes"] if item["path"] == tool["index"])
    assert prior["snapshot"] == pins["revision"] and row["archive"] == pins["snapshotUrl"]
    assert prior["architecture"] == pins["architecture"] == row["architecture"]
    assert prior["sha256"] == tool["sha256"] and prior["version"] == tool["revision"]
    assert prior["filename"] == tool["package"].rsplit("/", 1)[-1]
    assert prior["indexPath"] == index["path"] and prior["indexSha256"] == index["sha256"]
    assert any(item["sha256"] == index["sha256"] for item in pins["metadata"])
    if base == "arch":
        assert prior["sourcePin"] == {
            "upstreamCommit": source["revision"], "packagingCommit": source["packagingRevision"],
        }
    else:
        assert prior["sourcePin"] == {
            "descriptorSha256": source["descriptorSha256"], "sourceVersion": source["revision"],
        }
    assert prior["rights"]["use"] == tool["boundary"] == "build-host-only"

def classify(before, after, changed):
    if not after["retrievalVerified"]:
        return "hold-missing-retrieval-evidence", None
    if {"sourcePin", "sha256", "architecture", "snapshot", "indexPath", "indexSha256",
        "displayName", "version", "filename", "inputRevision"}.intersection(changed):
        return "hold-new-reviewed-input-revision", None
    if before["trustPolicy"] != after["trustPolicy"]:
        return "hold-security-review", None
    if before["rights"] != after["rights"]:
        return "hold-rights-review", None
    if changed == ["locator"]:
        return "retain-input-revision", before["inputRevision"]
    raise AssertionError(f"no recognized comparison: {changed}")

seen = set()
for case in study["cases"]:
    before = baseline[case["base"]]
    assert case["amend"].keys() <= before.keys()
    after = before | case["amend"]
    assert before["displayName"] == after["displayName"]
    assert before["version"] == after["version"]
    assert all(row["locator"].split("/")[2].endswith(".invalid") for row in [before, after])
    changed = [key for key in before if before[key] != after[key]]
    assert changed == case["expectedChanged"], (case["id"], changed)
    verdict, revision = classify(before, after, changed)
    assert (verdict, revision) == (case["expectedVerdict"], case["resultingInputRevision"])
    assert case["id"] not in seen
    seen.add(case["id"])
    print(case["id"], before["inputRevision"], ",".join(changed), verdict, revision or "-", sep=" | ")
assert seen == {f"{base}-{kind}" for base in baseline
                for kind in ("reference", "contrast", "unverified", "changed-trust")}
PY
```

Expected: eight independent records, with a retained input revision only for the two verified locator-only moves. Both changed digest/source cases require a new review, and the two controls per base stay on hold. The actual artifact check remains **Not run**.
