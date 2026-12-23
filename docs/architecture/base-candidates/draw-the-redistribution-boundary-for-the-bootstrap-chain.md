# OSB-004: Bootstrap input disposition worksheet

Paper study for [OSB-004](https://github.com/Astraive/Ferox/issues/13).
The [vision's Linux host responsibilities](../../product/vision.md#63-system-responsibilities)
and [open architecture decisions](../ecosystem-architecture.md#open-decisions)
define scope, not permission. Apply the
[FND-001 input policy](../image-input-policy.md) and the shared
[OSB-001 comparison target](map-the-route-from-empty-staging-to-a-native-root.md):
an empty x86_64 (Debian amd64) staging root, a native package database and
shell, no desktop, and no network during assembly or shell access. Use one
BIOS boot-asset example for each base to compare like roles; no boot path or
media is approved. Resolve and retain inputs before network isolation.

The worksheet classifies selected inputs, not the whole dependency closure.
The intended uses below are review boundaries, not release dispositions.
Only exact input bytes, the upstream terms for their intended use, and the
needed evidence can support a separate distribution decision. An index, a
digest, a valid signature, a public download or an upstream package label
does not substitute for that decision.

## Reference: pinned inputs with review routes

| Base and role | Exact input and intended boundary | Review owner | Required upstream evidence before a distribution decision |
| --- | --- | --- | --- |
| Arch · source | [Archiso v92](https://github.com/archlinux/archiso/tree/8e3ead17e1e5cfde503534d23be918b8787d3dd3), with [Arch's 92-1 packaging revision](https://gitlab.archlinux.org/archlinux/packaging/packages/archiso/-/tree/eae5a23075bf9100d00155449a22d36c940b3b7e). Source/recipe provenance and potential accompanying source; not a target payload. | Ferox build maintainer | Exact upstream source, recipe, patches and their hashes; upstream license and notice files; map the retained source and any local changes to the exact binary that would be supplied. |
| Arch · build utility | `archiso 92-1` (any), build host only in this example. | Ferox build maintainer | Pinned package bytes/signature, exact recipe and corresponding source; contents and notices for the tool bundle if shared; record whether any files supplied by the tool enter the image and review them by shipped role. |
| Arch · boot asset | `usr/lib/syslinux/bios/ldlinux.c32` from `syslinux 6.04.pre3.r3.g05ac953c-5` (x86_64), example BIOS media inclusion. | Distribution and licensing reviewer | Exact package-to-member mapping and the extracted asset digest; applicable member-level terms and notices, matching source/patches, and any resulting obligations for copies placed on media. |
| Arch · runtime package | `bash 5.3.20-1` (x86_64), example root payload. | Distribution and licensing reviewer | Exact native package identity and matching upstream/packaging source, patches, terms and notices; dependency, generated material and corresponding-source disposition for the proposed copy. |
| Debian · source | [debootstrap 1.0.141 source](https://sources.debian.org/src/debootstrap/1.0.141/). Source/recipe provenance and potential accompanying source; not a target payload. | Ferox build maintainer | Exact versioned source package identity and files, Debian packaging/patches and `debian/copyright`; map the source to the exact binary and any local changes. |
| Debian · build utility | `debootstrap 1.0.141` (all), build host only in this example. | Ferox build maintainer | Exact authenticated index-to-package reference and bytes, matched source package and notices for a shared tool bundle; classify any tool-supplied bytes carried into the artifact separately. |
| Debian · boot asset | `usr/lib/grub/i386-pc/normal.mod` from `grub-pc-bin 2.12-9+deb13u4` (amd64), example BIOS media inclusion. The path describes the GRUB target, not the guest CPU architecture. | Distribution and licensing reviewer | Exact package-to-member mapping and extracted digest; the matching `grub2` source revision, file-specific terms, patches and notices for proposed media inclusion. |
| Debian · runtime package | `bash 5.2.37-2+b10` (amd64), example root payload; index names source `bash 5.2.37-2`. | Distribution and licensing reviewer | Reconcile the binary revision to that exact source revision and build inputs; retain packaged terms and notices, patches and dependency dispositions for the proposed copy. |

Use the [Arch archive for 2026-12-15](https://archive.archlinux.org/repos/2026/12/15/)
and [Debian archive snapshot 2026-12-15 02:52:09 UTC](https://snapshot.debian.org/archive/debian/20261215T025209Z/).
The index identities support classification. Package bytes, trust chains,
member digests, complete source/notice sets and binding grants were not
verified by this worksheet. The security reviewer owns archive trust
verification; the distribution and licensing reviewer owns the release
rights record for every shipped or separately supplied component, even
where the build maintainer gathers the evidence.

**Reference verdict:** Both base worksheets identify the four input roles,
their evidence owners and what has to be collected. Distribution remains
pending review for both; none of the input rows is release-approved.

## Contrast: replace only the runtime input

Return to the same starting conditions for each base, retaining the exact
source, build utility and boot asset rows. Replace the example runtime
package with the hypothetical `runtime-blob-fixture/v1`. The file is only a
worksheet input, with no supplied payload or grant. Assume the replacement
is indexed and its exact bytes and signature would otherwise verify; these
are contrast assumptions, not observations. Its versioned identity makes
the comparison repeatable but does not establish any distribution rights.

The first changed review step is the runtime row's grant/terms check. In
both bases, the distribution and licensing reviewer records **pending:
no documented grant** and withholds that proposed copy from any
distributable artifact. Do not treat missing terms as either permission or
a final denial. Obtain applicable terms for the exact bytes and intended
use, plus corresponding source/notices where required, or review removal
or a separately pinned replacement. The three unchanged rows remain
pending on their original evidence; nothing advances the release decision.

## Repeat the paper review

Open the [versioned fixture](examples/osb-004.json) and use the recorded
policy revision. From each pinned archive, compare the SHA-256 of the
recorded package and contents indexes. Match the package version, filename
and recorded checksum to the relevant package index, and use the contents
index to check the boot member's owning package. Confirm the Arch commit and
packaging revision against the FND-001 source record. Compare the Debian
source descriptor digest and read the versioned copyright references for
[debootstrap](https://sources.debian.org/src/debootstrap/1.0.141/debian/copyright/),
[grub2](https://sources.debian.org/src/grub2/2.12-9%2Bdeb13u4/debian/copyright/)
and [bash](https://sources.debian.org/src/bash/5.2.37-2/debian/copyright/).
These are leads for review, not a conclusion about the chosen media.

This offline replay checks the worksheet's classification and separate
verdicts. It doesn't obtain or authenticate payloads or adjudicate rights.
Run from the repository root with Python, then attach the exact PR revision,
base and case IDs, first changed step, independent reviewer and dated
classification or hold to the issue.

```python
import json
import re
from pathlib import Path

p = Path("docs/architecture/base-candidates/examples/osb-004.json")
record = json.loads(p.read_text(encoding="utf-8"))
assert record["scope"] == "paper-only"

requirements = {
    "source": ("source-reference", "Ferox build maintainer"),
    "build-utility": ("build-host-only", "Ferox build maintainer"),
    "boot-asset": ("proposed-bios-media-copy", "Distribution and licensing reviewer"),
    "runtime-package": ("proposed-root-payload", "Distribution and licensing reviewer"),
}
hex256 = re.compile(r"[0-9a-f]{64}")
bases = {}
for base in record["bases"]:
    indexes = {entry["path"]: entry["sha256"] for entry in base["indexes"]}
    assert len(indexes) == len(base["indexes"])
    assert all(hex256.fullmatch(digest) for digest in indexes.values())
    rows = {row["role"]: row for row in base["inputs"]}
    assert len(rows) == len(base["inputs"]) == 4 and rows.keys() == requirements.keys()
    for role, row in rows.items():
        assert (row["boundary"], row["reviewOwner"]) == requirements[role]
        assert row["revision"] and row["requiredEvidence"]
        if role != "source":
            assert row["index"] in indexes and hex256.fullmatch(row["sha256"])
        if role == "boot-asset":
            assert row["member"] and row["memberIndex"] in indexes
    assert base["id"] not in bases
    bases[base["id"]] = rows

fnd = json.loads((p.parent / "../../input-policy/examples/fnd-001.json").read_text())
pin = next(case for case in fnd["cases"] if case["id"] == "pinned-reference")
assert bases["arch"]["source"]["revision"] == pin["upstreamSource"]["revision"]
assert bases["arch"]["source"]["packagingRevision"] == pin["packagingSource"]["revision"]
assert bases["arch"]["build-utility"]["sha256"] == pin["packageSnapshot"]["samplePackage"]["sha256"]
assert hex256.fullmatch(bases["debian"]["source"]["descriptorSha256"])

contrast = record["contrast"]
role, blob = contrast["replaceRole"], contrast["replacement"]
assert role == blob["role"] == "runtime-package"
assert blob["synthetic"] and blob["identityAndTrust"] == "assume-valid-for-paper-contrast"
assert (blob["boundary"], blob["reviewOwner"]) == requirements[role]
assert blob["revision"] and blob["requiredEvidence"]

seen = set()
for case in record["cases"]:
    key = (case["base"], case["case"])
    assert key not in seen
    seen.add(key)
    baseline = bases[case["base"]]
    rows = dict(baseline)
    if case["case"] == "contrast":
        rows[role] = blob
        assert [k for k in baseline if rows[k] != baseline[k]] == [role]
        assert rows[role]["documentedGrant"] is None
        verdict = "hold-undocumented-grant"
    else:
        assert case["case"] == "reference" and rows == baseline
        verdict = "worksheet-ready-for-review"
    assert (verdict, "pending") == (case["expectedVerdict"], case["expectedDistribution"])
    print(case["id"], verdict, "distribution pending", sep=": ")

assert seen == {(base, case) for base in ("arch", "debian") for case in ("reference", "contrast")}
```

## Recommendation and open decisions

Prefer Arch for further paper review in line with FND-001, not as an
accepted base. Its dated rolling inputs and separable packaging change
history require retaining the exact corresponding sources on every refresh.
Debian is a viable alternative for this comparison; the stable suite still
requires mapping binary rebuilds and per-file terms back to exact source,
and would change native integration. The shortcut of granting a whole
base permission from its repository or package labels is rejected for
both.

This worksheet's preparer is Sol 6.2 High. An independent planning reviewer
approved it on 17 December 2026
([review](https://github.com/Astraive/Ferox/pull/271#issuecomment-7807520273)); this does not replace the
distribution and licensing reviewer. The project owner has since accepted Arch
Linux in [FND-001](../image-input-policy.md), and
[F0](https://github.com/Astraive/Ferox/issues/8) remains separate. No build,
installation, binary publication or permission decision was performed.
