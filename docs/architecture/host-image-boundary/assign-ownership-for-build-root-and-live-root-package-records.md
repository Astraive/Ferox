# Native shell ownership from build root to live root

Paper study for [OSB-017 #19](https://github.com/Astraive/Ferox/issues/19). A
resolver can propose a package; only Ferox can admit it as an image input
under host policy. Within a root, that root's native package inventory is
the authority for file ownership. A package name or path outside that root
cannot transfer ownership. This is a proposed evidence boundary, not a
native transaction, implemented interface, image test, or F0 approval.

## Pinned design inputs

- [Composition rules at `0b51936`](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/product/vision.md#42-composition-rules):
  matching names alone do not make packages interchangeable.
- [Ecosystem boundaries at `0b51936`](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/architecture/ecosystem-architecture.md#boundaries):
  foreign package ecosystems remain isolated from native host ownership.
- [FND-003 paper contract at `ea2075c`](https://github.com/Astraive/Ferox/blob/ea2075ca5a7ea7dff82e43c05d944bb93c8eca8e/docs/architecture/host-package-transaction-boundary.md):
  Scud resolves for the target, Ferox owns host policy, and each root has
  one native package ownership authority. This is context, not an open
  prerequisite or a claim that the interface exists.

## Ownership diagram

```text
Scud resolver proposal
  ecosystem + package revision + intended root
            |
            v
Ferox host inclusion decision
  exact admitted native input for this build
            |
            v
Build root B / its native manager
  observed package record + (B, /usr/bin/bash) -> native input
            |
            | reconcile sealed image manifest and root-specific inventory
            v
Candidate live root L / its native inventory
  (L, /usr/bin/bash) -> matching native input

Isolated foreign root U / its own manager
  (U, /usr/bin/bash) -> foreign package
  No host inclusion and no ownership edge to B or L.
```

Ferox may record a request, a profile inclusion, or a build decision; those
are not file owners. The native package records in `B` and `L` are separate
observations. Carry the admitted artifact identity and expected path into
the image manifest, then compare the matching native owner in the
candidate live inventory. An inclusion decision, a build-root listing,
or a detached manifest alone cannot establish the candidate live owner.
Keep the exact root identity with each record; do not compare only a
basename or the path string.

## Controlled paper comparison

Both cases start with an empty host build root, the previously recorded
native shell `native:bash@N1` in the prior live inventory, and the same
synthetic host inclusion record permitting `native:bash@N2`. There is no
authorization to update or replace that prior image. `B`, `L`, and `U`
are symbolic root identities, not machine paths. A supplied candidate live
inventory is scoped to the hypothetical output, not the prior live image.

| Case | Resolver proposal | Host inclusion | Build and candidate live evidence | Paper verdict |
| --- | --- | --- | --- | --- |
| Reference | `native:bash@N2`, target `B`, proposed logical path `/usr/bin/bash` | Matches the exact host record and ecosystem | `B` and candidate `L` each report their own native ownership of the path by `native:bash@N2`, matching the hypothetical manifest | Stage, inclusion and observed file ownership are distinct. The candidate's native owner matches; no actual build or runtime result follows. |
| Contrast | Substitute `foreign:bash@F1`, target isolated `U`, same display name and path | Hold the host plan at the package ecosystem, identity and target mismatch | No host build or candidate live owner can be inferred. A record for the same path in `U` belongs only to `U`; the prior `L` owner is still `native:bash@N1`. | No host shell ownership transfer. A held plan does not imply a new image or deletion from the prior one. |

Keeping the root and exact artifact with each observation costs additional
inventory and reconciliation evidence. It avoids treating compatible
display names, paths, or solver output as interchangeable authority.
Delegating host inclusion to the resolver would be simpler but would lose
the explicit host policy boundary. A future approved host export would
need its own scope and would not make a foreign package the host owner;
no export, service startup, or package command is part of this study.

**Independent planning reviewer:** pending; reproduce both classifications
against the dated revision and record a decision or hold. **Remaining
decision owner:** Ferox maintainer for image admission and evidence
requirements; Scud and native package maintainers review the corresponding
resolver and per-root inventory responsibilities. A paper recommendation
is not parent or milestone sign-off.
