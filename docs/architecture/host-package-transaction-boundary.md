# Ferox–Scud host package transaction boundary

**FND-003 | Contract v1 | Status: roles accepted.** The project owner accepted its division of roles on 23 December 2026: Scud chooses and applies packages, Ferox approves changes and decides about recovery ([record](https://github.com/Astraive/Ferox/issues/8#issuecomment-8002379285)). The rest is a reviewed specification. An independent paper review on 16 December 2026 found nothing that blocks it ([review](https://github.com/Astraive/Ferox/pull/150#issuecomment-7786531349)).

This decision record addresses [Ferox #7](https://github.com/Astraive/Ferox/issues/7). It defines what Ferox needs to approve and recover a package transaction. It does not choose a wire format, CLI, adapter implementation, checkpoint technology, or storage layout. It does not authorize live writes or pass the F0 gate. No part of it is implemented: the first image has no Scud, and its packages are managed with pacman.

Version 1 settles who decides what: Scud chooses and applies packages, Ferox approves the plan and decides about host recovery, and each root's own package manager keeps its inventory. A change of these responsibilities needs a v2 and a new decision. Names, formats and commands stay open. The tests of a real transaction belong to [F3](../project/management/planning/milestones.md#f3--package-integration--updates).

## Responsibilities

| Party | Owns | Does not own |
| --- | --- | --- |
| Scud | Source trust and candidate selection, native solver resolution, target-specific apply, inventory and ownership-intent reconciliation, package/operation receipts | Ferox's host policy, boot or system restore decisions |
| Ferox | Profile requests and host policy, explicit user approval, host checkpoint coordination, deciding whether to hold, accept the observed result or authorize recovery | Resolving native dependencies or claiming a package change the native inventory cannot establish |
| Native manager for each root | Installed inventory, physical package ownership, dependency closure, and its own locks | Profile membership, authorization to start services, or ownership of any other root |

Use one native manager as authority per root. A foreign plan resolves and applies inside its matching isolated userland. It must not change the host package database or claim host kernel, boot, system-library, or service files. Any host export or integration write requires its own explicit approved scope; it does not make a foreign package the host file owner. Reject an adapter or package whose expected hooks cannot stay within the approved effect boundary.

## Records at the boundary

Names below describe a proposed v1 contract, not serialized field names.

| Record | Minimum information and checks |
| --- | --- |
| Request | Version, operation, requester, participating manual/profile/project intents, host policy revision, and target constraint. An intent is not an installed package. |
| Frozen plan | Plan ID and immutable fingerprint; concrete package/version/architecture, trusted source/release/metadata identity, and proposed adds/upgrades/removals; target kind and stable root identity plus observed inventory generation; exact allowed native database, file and ownership-intent effects; privilege and separate activation/start/reboot implications; proposed checkpoint scope, limitations, and exclusions. Report unknown effects as unknown, not empty. |
| Approval | Explicit approving actor, plan ID/fingerprint, stable target and inventory generation, validity window, and allowed effects. This grants package application only. A new source, root, generation, policy, effect, expired approval, or unsupported major version stops application. Request a fresh preview and approval; don't reuse the old approval. |
| Apply receipt | Transaction ID, plan ID/fingerprint, target, checkpoint identity (or explicit unavailable/unsupported with the approved limitation), per-root outcome, actual package and ownership deltas from native evidence, activation/service status, incomplete steps, and next recovery action. A download, installer return code, or export alone is not proof of commit. |
| Reconciliation result | Transaction ID and checkpoint, expected vs observed inventories and intent sets, affected boot/config/export state where applicable, evidence source, disposition, and unresolved effects/data exclusions. Keep this as a new result linked to the original transaction, not a rewrite of its history. |

Ferox previews without host writes: use read-only existing sources and native inventory or stop if fresh inputs need a separate authorized refresh. Cancel before approval creates no checkpoint, persistent journal, downloads, package changes, profile ownership, activation or service changes. After approval, acquire appropriate Ferox and native locks, revalidate the bound facts, then durably correlate authorization, target and checkpoint before starting native apply. Record a checkpoint for the approved scope where supported; if required coverage is missing, stop. If policy permits a plan without full recovery coverage, make the limitation explicit before approval. A host checkpoint may cover system root, native database and applicable boot/config as a coordinated set; foreign root checkpoints have their own scope. Do not imply personal data, external effects, or unlisted roots are restored.

**Installation** records an installed package and matching intent only after observation. **Activation** changes approved configuration or exports and requires separate consent. **Service startup**, enablement, restart, or reboot is a separate effect and is not implied by either prior action. If installation is verified but activation fails, report installed/activation pending rather than reinstalling or claiming success for both.

## Paper fixtures

These labels are synthetic, not installed versions, host paths, or architecture decisions.

| Plan | Trusted source and target | Proposed effects and authorization |
| --- | --- | --- |
| N — native `jq` | Pinned Arch-compatible source snapshot and package identity `native:jq@N1`; host root `H`, inventory `H0`, native manager for `H` | Add `native:jq@N1` and its disclosed native dependency set to `H`; record independent manual and profile intents. Bind approval to plan N, fingerprint N-v1, `H/H0`, listed writes and checkpoint `CH`. No activation or startup. |
| F — isolated `jq` | Pinned Ubuntu source snapshot and package identity `ubuntu:jq@F1`; existing isolated root `U`, inventory `U0`, matching native manager inside `U` | Add `ubuntu:jq@F1` and its disclosed dependencies only to `U`; record foreign profile intent and scoped transaction metadata. Bind approval to F, fingerprint F-v1, `U/U0`, listed writes and checkpoint `CU`. No host export, activation, startup or host package changes. |

## Transition review

Start with fixture `H0` and `U0`: both `jq` variants absent; no `jq` intents, services stopped. Each row branches from the stated before state, not from an assumed successful prior row.

| Event | Before → after (inventory, intent ownership, other effects) | Decision and evidence required |
| --- | --- | --- |
| Preview and cancel N or F | `H0/U0; none → H0/U0; none`. No persistent host writes or checkpoint. | Cancelled; only an in-memory plan, no adapter apply and no ownership change. |
| Revalidate N after drift | `H0 → Hx` from an external native change before Ferox applies N; Ferox adds no package or intent changes. | Generation or policy no longer matches approval. Stop before checkpoint/apply and require a new preview and approval. |
| Commit N | `H0/U0; none → H1/U0; manual + profile owners of native jq`. Services remain stopped. | Scud receipt and host native inventory agree on actual versions and intent deltas; Ferox correlates `CH`. |
| Commit F after N | `H1/U0 → H1/U1`. Native intent set unchanged; foreign package owned in `U`, with its own profile intent. | Scud receipt for `U` matches `CU`; host native inventory and protected files stay unchanged. Proposed foreign ownership of a host-critical file is rejected before approval. |
| Remove N's profile after commit | `H1; manual + profile → H1; manual only` for native jq; `U` unchanged. | Detach only that profile’s intent. The same retention applies to a direct native explicit install even without a Scud manual-intent record. Preserve ambiguous ownership until reconciled; require a separate approved, solver-checked removal plan for an otherwise eligible package. |
| Interrupt N after native apply begins | `H0 → H?`; actual installed state may differ from both `H0` and approved `H1`; no successful ownership/activation/startup record. | **Hold:** Ferox owns host recovery and freezes new mutations on affected targets while Scud reads the journal, native inventory, intent ledger and partial adapter evidence under appropriate locks. Don't replay. Report reconciled-applied only if observed effects match the approved plan and missing metadata can be safely reconstructed. Otherwise require separate recovery approval and verify `CH` restores its declared scope, or return needs repair. |
| Interrupt F after native apply begins | `H1/U0 → H1/U?`; native host and its intents remain untouched. | Scud owns foreign-root diagnosis and repair, reports evidence and result to Ferox, and holds writes in `U`. No host restore for a foreign-only failure. Reconcile only observed matching effects, verify a supported and approved `CU` restore, or return needs repair. |

For either interruption, an active native lock, contradictory state, unknown ownership, missing journal/checkpoint, insufficient recovery coverage, or an unexpected host effect stops further mutation of the affected scope. Preserve evidence and user data, report exactly what remains uncertain, and require an approved repair plan. Do not mark a root restored without comparing inventory, intent, and the checkpoint's declared components. Report each root independently; a multi-root request is not an atomic cross-root commit.

**Review evidence:** Read across the two plans and compare before/after ownership and writes at each transition. This table demonstrates the proposed decisions on paper only. Native transactions, checkpoint restore, and actual guest/host behavior are **not run**.

**Sources:** [Ferox ownership boundaries](ecosystem-architecture.md#boundaries), [Ferox composition rules](../product/vision.md#42-composition-rules), and Scud's pinned [ownership](https://github.com/Astraive/Scud/blob/0a659a872a055dfb8fb2dac3a3b6d55bcd40286e/docs/architecture/package-management-architecture.md#7-dependency-ownership-and-conflicts), [transaction lifecycle](https://github.com/Astraive/Scud/blob/0a659a872a055dfb8fb2dac3a3b6d55bcd40286e/docs/architecture/package-management-architecture.md#9-installation-and-transaction-lifecycle), and [recovery](https://github.com/Astraive/Scud/blob/0a659a872a055dfb8fb2dac3a3b6d55bcd40286e/docs/architecture/package-management-architecture.md#14-updates-rollback-and-repair) design sections.
