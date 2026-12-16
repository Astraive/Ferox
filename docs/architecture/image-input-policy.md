# FND-001: host base and image input policy

**Recommendation, not accepted:** Keep Arch Linux as the first Ferox image candidate. Do not use Debian 13 (trixie) for this first image unless the owner revisits the host-base decision. Hold the build until the input and review conditions below are met. This decision record is for [FND-001](https://github.com/Astraive/Ferox/issues/5), not an image, release policy, or [F0 sign-off](https://github.com/Astraive/Ferox/issues/8).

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

## Build holds and ownership

- The **Ferox build maintainer** must review the exact architecture/profile, freeze the full package and source closure, and demonstrate that it resolves without moving inputs.
- The **security reviewer** must verify the package signature/keyring chain and the policy for accepting and refreshing a frozen archive. This paper example retained only one archived package digest and detached signature; do not extend the verified seed result to that package.
- The **distribution and licensing reviewer** must document each bundled component's rights, notices and required corresponding source. The seed remains a reference and is not designated for redistribution.
- The **project owner and independent reviewer** must attach the accepted base/input decision and evidence to FND-001/F0 before the hold is lifted. The eventual recovery test and actual boot evidence belong to the subsequent scoped work, not this decision.
