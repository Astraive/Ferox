# OSB-002: dated snapshot recovery after a repository advances

[OSB-002 / #11](https://github.com/Astraive/Ferox/issues/11) ·
[FND-001 input policy](../image-input-policy.md) ·
[Ferox input revision](https://github.com/Astraive/Ferox/tree/94cde6abe0f78b7bd5d88ec68f4a76a0e8efe729) ·
[Exact source pins and synthetic cases](examples/osb-002.json)

**2026-12-17 UTC; paper study, not a verified restore.** Both candidates use
the same x86-64 goal: a native Linux kernel, a Bash shell and core file tools,
with a complete authenticated native package closure available offline. The
recorded packages trace that requirement through each archive; they are not
the complete closure, an image input lock or evidence of a functional guest.

## Dated snapshot availability

Availability below means the named metadata was actually fetched and checked
on the study date. The two recovery scenarios are synthetic. Each uses the
same original package set and offline requirement; only retained inputs change.

| Candidate and immutable identity | Observed earlier package set | Reference: original kept when the repository advances | Contrast: only rolling head survives |
| --- | --- | --- | --- |
| **Arch-derived x86_64.** [2026-12-15 archive](https://archive.archlinux.org/repos/2026/12/15/) plus the recorded SHA-256 of `core.db` and `extra.db`, and exact package member paths/digests. | Both indexes matched FND-001. The `core.db` records pin `linux 7.3.8.arch1-1`, `bash 5.3.20-1` and `coreutils 9.12-3`. Signature data was listed, but no Arch package signature or payload was verified in this study. | **Original snapshot only, conditional.** Verify both frozen indexes, then obtain and authenticate only the locked package filenames and full dependencies. Keep the dated metadata, package signatures, applicable keyring and exact bytes in a read-only offline copy. Metadata read: **9,248,070 B**; three sampled payload sizes: **163,785,603 B** from index records, not a closure estimate. | **Hold: original unavailable.** The head cannot identify the missing coherent dated index set. Individual historical packages, even with authentic signatures, do not establish which full set belonged to that date. Stop before resolution; no current package may substitute. |
| **Debian 13 trixie amd64.** [Exact main archive import 2026-12-15 02:52:09 UTC](https://snapshot.debian.org/archive/debian/20261215T025209Z/) plus the recorded `InRelease` SHA-256 and its authenticated amd64 index digest. | The service's browsable import showed the exact timestamp. Two trixie keys verified `InRelease`; its SHA-256 entry matched `main/binary-amd64/Packages.xz` in digest and size. Index records pin `bash 5.2.37-2+b10`, `coreutils 9.7-3` and `linux-image-amd64 6.12.117-1` plus that metapackage's exact kernel package dependency. No .deb was fetched. | **Original snapshot only, conditional.** Verify the original import, signed release, index and exact pool files; keep the applicable keyring, complete dependency set and a read-only offline copy. Metadata read: **9,819,724 B**; four sampled payload sizes: **113,014,284 B** from index records, not a closure estimate. | **Hold: original unavailable.** A current `trixie` or `stable` suite is not the captured import. A nearby timestamp selected by the service is not automatically the original, even if some objects match. Stop before resolution; no next import or newer package may substitute. |

[Arch Linux Archive retention](https://wiki.archlinux.org/title/Arch_Linux_Archive)
distinguishes dated indexes from older package-by-package storage. A
historical package redirect is useful only if it supplies the original bytes
matched against the retained index/lock and expected signature. It cannot
restore a missing index. [Debian Snapshot](https://snapshot.debian.org/)
documents resolving an absent requested timestamp to the latest earlier
import. Confirm the actual returned import and all content digests. A byte
match does not by itself repair missing timestamp provenance in this study.

The full storage and review cost remains unmeasured for both candidates:
enumerate and retain native dependencies and trust material, verify the
frozen copy, and prove offline resolution before considering a restore.
The sample byte counts are not a total download estimate, a guest footprint
or a basis for choosing a distribution. The Debian row is a base-archive
comparison, not a maintenance policy or permission to omit security sources.
The captured Debian release has no `Valid-Until` field; it does not attest
current freshness. No signature or freshness checks were disabled.

## Repeat the verification

1. At the linked Ferox input revision, read the FND-001 example's dated
   index pins. Fetch only the four metadata URLs from the fixture while
   verifying online provenance. Compare the raw SHA-256 and byte counts;
   approved, pinned offline copies may replace the download for a review.
2. In the retained Arch databases, find the sample `core.db` entries and
   compare each name, version, filename, size and digest. Matching index
   bytes is not package signature or package-presence verification.
3. Confirm the exact Debian import from the archive's dated page. Verify
   `InRelease` using pre-trusted trixie automatic and stable keys matching
   the fixture (see the [Debian archive key identities](https://ftp-master.debian.org/keys.html)).
   `sqv 1.3.0` verified both distinct trixie signatures using the two
   named keyrings; a third signature was not verified under those two
   keys. Read the SHA-256 block of the authenticated release to verify
   the compressed index's exact path, size and hash. In the parsed index,
   compare each listed package record and the metapackage dependency.
   None of these checks uses APT to update or install.
4. Classify the synthetic cases from the repo root using the notebook
   below. Preserve the first failing condition; the contrast stops
   before a replacement index or package is selected.

```python
import json
from pathlib import Path

p = Path("docs/architecture/base-candidates/examples/osb-002.json")
study = json.loads(p.read_text(encoding="utf-8"))
assert study["syntheticCases"] and study["reviewOnly"]
for row in study["cases"]:
    original = study["candidates"][row["candidate"]]["revision"]
    if row["returnedRevision"] is None:
        result = "hold-original-unavailable"
    elif row["returnedRevision"] != original or not row["metadataMatches"]:
        result = "hold-identity-mismatch"
    elif not row["trustVerified"]:
        result = "hold-unverified-trust"
    elif not row["closureComplete"]:
        result = "hold-incomplete-closure"
    else:
        result = "original-snapshot-only"
    assert result == row["expected"], row["id"]
    print(row["id"], result)
```

## Review and remaining decision

**AC1:** the table and fixture record exact revisions, digests and the
reconstruction work per candidate. **AC2:** both head-only cases stop at
missing original state; there is no recovery claim. **AC3:** the metadata
checks and ten synthetic classifications are repeatable; an independent,
dated review at the PR head is still required. The fixture's successful
cases assume a complete authenticated closure; none was observed here.

**Recommendation:** retain a verified copy of the original snapshot and
dependency closure before relying on either candidate; keep a new snapshot
as a new decision, never as recovery of the old set. Arch aligns with the
current FND-001 proposal but needs explicit archival/refresh discipline.
Debian provides independently addressable imported metadata; its distinct
archive/security choices and timestamp ambiguity still need explicit review.
No formal reviewer dissent has been recorded; a thinner archive retention
requirement remains unresolved and is not equivalent to offline recovery.
Study by **Sol 6.2 High**. The independent planning reviewer should attach a
dated disposition; the Ferox build maintainer owns the retention proposal,
and the project owner owns the FND-001 base decision.

No package payload, source rebuild, image, boot, real restore, licensing
determination, support claim or gate approval was part of this study.
