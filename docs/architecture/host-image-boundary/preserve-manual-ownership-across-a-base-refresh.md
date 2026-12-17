# Preserve manual package ownership across a base refresh

Paper study for [OSB-020 #26](https://github.com/Astraive/Ferox/issues/26).
It classifies the proposed results of one sample refresh. It does not
authorize a refresh, approve a package, remove or install anything, or
test a Scud interface. The live and build targets remain **Not run**.

## Pinned inputs

- [OSB-017 ownership diagram](https://github.com/Astraive/Ferox/blob/75a1289f7c5c478ea54f9086ff2a91493699c096/docs/architecture/host-image-boundary/assign-ownership-for-build-root-and-live-root-package-records.md)
  ([completed prerequisite #19](https://github.com/Astraive/Ferox/issues/19))
  separates resolver proposals, host policy, and each native root inventory.
- [FND-003 transaction boundary](https://github.com/Astraive/Ferox/blob/ea2075ca5a7ea7dff82e43c05d944bb93c8eca8e/docs/architecture/host-package-transaction-boundary.md)
  keeps independent manual and profile reasons. Detaching a profile reason
  is not a native removal plan.
- [Composition rules](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/product/vision.md#42-composition-rules)
  protect explicit installs; [ecosystem boundaries](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/architecture/ecosystem-architecture.md#boundaries)
  leave ecosystem-specific resolution to Scud and host policy to Ferox.

## Separate package evidence from ownership reasons

The host native manager for root `H` reports the installed artifact and
file owner. A base manifest, explicit operator request, or profile records
a reason to retain a package; it does not own its files. Scud reconciles
the native inventory with the intent ledger for that exact root. Ferox
owns the host policy and decides whether to accept the evidence, hold
the change, or request separately authorized recovery. An external
resolver cannot overrule any of these boundaries.

## Controlled comparison

Both arms start at the same synthetic prior native inventory `H/G0`.
`base-tool@B1` is base-owned by the cited manifest; `local-tool@L1` has an
independent explicit operator request `manual-local` and is also named by
`profile-dev`. The fictional refresh supplies the same reviewed base
mapping `B1 → B2` and candidate inventory `H/G1` in both arms. It leaves
the local artifact identical. The contrast changes only the selected
profile set; exact root, inventories, manual request and base manifest
remain fixed.

| Case | Base tool | Local tool | Paper verdict |
| --- | --- | --- | --- |
| Reference: profile still selected | `B1 → B2` on the base-manifest reason; native manager for `H` remains file owner | `L1 → L1`; `manual-local` and `profile-dev` remain separate | Both ownership sources and Scud's root-scoped reconciliation role are visible. |
| Contrast: profile detached | Same `B1 → B2` and base-manifest reason; same native authority | `L1 → L1`; drop only `profile-dev`, retain `manual-local` | Explicit request and matching package remain; no removal effect follows from profile detachment. |

A missing manual request record is not an absent request, and an
inventory from another root cannot prove the candidate inventory. Hold
on either gap instead of inferring a removal or rewriting the prior
record. Even an otherwise eligible removal needs its own solver-checked
and approved plan. This study does not propose one.

Tracking reasons separately requires a stable root, package identity and
evidence for each reason, but avoids losing an explicit request when a
profile changes. The planning reviewer should attach a dated result
bound to the exact revision, note any dissent, and return it to Ferox
host-policy maintainers for any later adoption decision. Reviewer and
adoption are pending at draft time; a recommendation is not sign-off.
