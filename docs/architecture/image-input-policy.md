# FND-001: host base and image input policy

**Accepted on 23 December 2026:** Arch Linux is the base of the first Ferox image, with its packages fixed to the Arch Linux Archive snapshot of 15 December 2026. The project owner approved exactly this, and Claude recorded it for them in [FND-001](https://github.com/Astraive/Ferox/issues/5). Debian 13 (trixie) is the rejected alternative; do not use it for this first image unless the owner revisits the decision. Moving to another snapshot is a new decision.

This accepts the base and the snapshot only. It is not a security or licensing review, permission to redistribute an image, a release policy, or the [F0 sign-off](https://github.com/Astraive/Ferox/issues/8). The [holds below](#build-holds-and-ownership) say what is still open.

## Why Arch first

| Criterion | Arch-derived candidate | Debian 13 alternative |
| --- | --- | --- |
| Manual administration | Use pacman for ordinary host administration. An update must resolve against a coherent repository set, not a mix of old and new packages. | APT/dpkg support direct host administration and explicit suite selection. Keep base and security inputs coherent and do not mix unrelated suites. |
| Offline operation | The [Arch Linux Archive](https://wiki.archlinux.org/title/Arch_Linux_Archive) exposes dated repository snapshots. For offline work, retain the required index, package and signature bytes rather than relying on a live mirror. | The [Debian snapshot service](https://snapshot.debian.org/) can pin the base and security archive imports to explicit timestamps. Offline operation likewise needs the resolved packages and authentication material. |
| Package ownership | Pacman owns the Arch host root. Scud may use native tools through the reviewed plan; foreign managers never write to this root. | APT/dpkg would own the host root. This needs a different native adapter target and an updated boundary review, not just different package names. |
| Source availability | Retain the exact package recipe revision, upstream sources, patches and applicable notices for retained components. A binary mirror alone is not a source receipt. | The Debian archive provides source package records alongside binaries. Pin the applicable source versions and notices; do not assume every available component may be redistributed. |
| Maintenance | Aligns with Ferox's proposed Arch direction and native-package contract, but Ferox must choose when to refresh and reverify the rolling input set. An old archive snapshot is not a current security update channel. | Debian's [stable release](https://www.debian.org/releases/trixie/) and security support reduce package churn. This can reduce refresh work but changes the project's host package and boot integration choices. |
| Recovery cost | Retain the known-good image, full package closure and manifests; rehearse restore from the frozen set without consulting a newer mirror. A package downgrade is not a data or system rollback guarantee. | A point release and its security archive can give a slower-moving baseline, but restore still needs the exact package set, local configuration and appropriate retained data. |

For this phase, Debian is a credible fallback, not a second supported host. If review finds that Ferox cannot maintain coherent Arch snapshot refreshes or an approved redistribution set, reopen the choice before building rather than silently switching distributions.

## What an input record must pin

1. **Scope and source:** Ferox revision, intended artifact and architecture, immutable upstream revision and exact packaging-source revision. A branch, floating tag or mirror alias is a discovery aid only.
2. **Package snapshot:** Exact archive date and repository set, architecture-specific index URLs and their hashes, and the resolved package filenames, versions, digests and source references. Store the complete dependency closure and recovery inputs before starting a build. A package marked `any` does not make the image architecture-independent.
3. **Verification material:** Record trusted keyring identity and key fingerprints, auth policy, signature/metadata digests and each observed verification result. Arch Boxes seed signatures are separate from Arch package signatures. An index digest pins bytes, not trust. For Debian, verify the [APT signature chain](https://manpages.debian.org/trixie/apt/apt-secure.8.en.html) for the exact suite/snapshot and keep historical validation separate from live freshness policy.
4. **Redistribution:** Track a license and any source/notice obligations per included component, the reviewer, and whether it may be bundled, redistributed only under conditions, used for reference, or excluded. Treat missing rights as hold. An accessible download or a valid signature grants no release permission.
5. **Drift and failures:** A missing snapshot, unreachable/mismatching artifact, signature failure or nonreplayable dependency closure blocks the affected build. Do not fall back to `latest`, swap repositories, or bypass signature checks. Record and review a new set explicitly.

## Worked review

The [FND-001 fixture](input-policy/examples/fnd-001.json) is complete for **source-identity comparison**, not for a build.

| Case | Input | Expected and observed decision |
| --- | --- | --- |
| Reference | Archiso plus an immutable upstream and packaging commit; two dated `x86_64` repository indexes; one Archiso package identity; a separately signed Arch Boxes image for lab reference | Pinned at review scope. The index bytes, package checksum and seed checksum were matched. The seed detached signature validated against the independently published Arch Boxes project key; the archived package signature was recorded, not validated as part of this paper check. **No build authorization.** |
| Contrast | Same base and architecture, but package snapshot omitted and a current mirror substituted | **Hold: missing snapshot.** There is no index identity or reproducible package-selection input. An otherwise verified seed cannot repair that gap. |

The signed Arch Boxes image is an upstream lab artifact. It is not a Ferox input root and does not establish how any Ferox image boots. The dated archive was reachable and its recorded index bytes matched; that observation does not claim the individual packages were built reproducibly from source.

## Partial upstream source replay

The [source replay record](input-policy/examples/fnd-001-source-replays.json) links three exact public Arch package archives to the immutable packaging recipes named by their embedded `.BUILDINFO` hashes. For each recipe, the commit-addressed and tag-addressed upstream inputs reconstructed the same unprefixed Git TAR checksum. The recorded archive digests are for those reconstructed TAR bytes, not for the compressed downloads. The recipes and builds were not run.

| Package | Recipe checksum replayed | Upstream tag signature in this review |
| --- | --- | --- |
| systemd 262.2-1 | SHA-512 | Verified against the recipe-pinned certificate |
| PAM 1.7.3-1 | BLAKE2b-512 | Verified against a recipe-pinned certificate |
| libseccomp 2.6.2-1 | SHA-256 and BLAKE2b-512 | Upstream GitHub reported valid; independent pinned-certificate verification was not rerun |

For PAM, the provider TARs omit files under `export-ignore`. Both replays restored only entries proven by the exact pinned upstream Git tree, as required by the [Arch Git source archive procedure](https://gitlab.archlinux.org/pacman/pacman/-/blob/v7.1.0/scripts/libmakepkg/source/git.sh.in). The release tarball was not substituted. The local consistency test checks the committed evidence against its stated scope; it does not fetch or replay the archives.

These observations do not authenticate the repository indexes, reverify the Arch package signatures, recheck membership in a frozen Ferox manifest, complete the package and source closure, or approve redistribution. No package was admitted or installed. They lift none of the holds below.

The [source and notice crosswalk](input-policy/fnd-001-source-notices.md) records selected upstream documents and packaging differences. It does not establish redistribution rights or change the build hold.

## Build holds and ownership

- The **Ferox build maintainer** must review the exact architecture/profile, freeze the full package and source closure, and demonstrate that it resolves without moving inputs.
- The **security reviewer** must verify the package signature/keyring chain and the policy for accepting and refreshing a frozen archive. This paper example retained only one archived package digest and detached signature; do not extend the verified seed result to that package.
- The **distribution and licensing reviewer** must document each bundled component's rights, notices and required corresponding source. The seed remains a reference and is not designated for redistribution.
- The **project owner** accepted the base and the snapshot on 23 December 2026. That part of the hold is lifted. The F0 decision still needs its own independent review and the owner's Go in [FQA-F0](https://github.com/Astraive/Ferox/issues/8). The eventual recovery test and actual boot evidence belong to the subsequent scoped work, not this decision.

Until the other holds are lifted, an image built from these inputs is a prototype for testing. The [image input lock](image-input-lock.md) names its inputs and marks every redistribution entry as unreviewed.
