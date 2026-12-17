# Separate package installation from first-start activation

Paper study for [OSB-018 #24](https://github.com/Astraive/Ferox/issues/24).
An approved native dependency can supply an optional service unit without
authorizing the host to enable or start it. Only Ferox sets host policy;
a resolver proposal, a native package receipt, or a unit file grants no
activation consent. No build, package transaction, service operation, or
milestone sign-off is part of this study.

## Pinned design inputs

- [Composition rules at `0b51936`](https://github.com/Astraive/Ferox/blob/0b519361cdca1cef174758baf97dced9978656fd/docs/product/vision.md#42-composition-rules):
  resolve optional dependencies without making all capabilities mandatory.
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
for enablement is not a grant for startup, and a first-start grant does
not imply enablement. Startup is not scheduled by the installer. If a
native package or adapter cannot keep incidental hooks within the agreed
effects, hold the candidate rather than granting the package an implicit
exception. Do not infer a stopped or running service from an offline
root, an enabled flag, or any old host process.

This separation adds a configuration record and explicit effect review,
but keeps a convenience dependency from silently selecting startup
policy. An implementation must still define its enforceable hook
boundary and evidence for a distinct live apply. Ferox's FND-003 owner
retains those decisions; changing the dependency or its policy needs
separate review. Paper author: Sol 6.2 High. Independent planning
reviewer and dated decision: pending in the pull request.
