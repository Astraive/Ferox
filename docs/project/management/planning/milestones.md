# Milestones

Use this proposed sequence to agree what each phase proves. The order is not a delivery calendar. Research can overlap; starting dependent implementation still requires its own entry evidence. See the [milestone registry](../../../../.github/project-management/milestones.json) and compare it with [GitHub milestones](https://github.com/Astraive/Ferox/milestones).

## F0 — Planning & decisions

**Outcome:** Choose a base and input policy, an evidence matrix and the host/package boundary.

- **Entry:** The product vision and ownership boundaries are available for review.
- **Exit:** Three recorded decisions; a traceable issue tree, project mapping and independent evidence review.
- **Watch for:** An open decision recorded as an accepted platform.
- **Gate:** `FQA-F0`.

## F1 — Minimal boot

**Outcome:** Boot one minimal image with no desktop or profiles required.

- **Entry:** F0 signed off; base inputs and target firmware agreed.
- **Exit:** Two clean builds compared, inputs and checksums recorded, agreed boot paths reach a usable headless console offline.
- **Watch for:** A generic Linux test image mistaken for Ferox.
- **Gate:** `FQA-F1`.

## F2 — Installation & recovery

**Outcome:** Install to a disposable target and prove rollback without losing unrelated data.

- **Entry:** F1 signed off; storage and rollback boundaries reviewed.
- **Exit:** Preview and cancel leave target untouched. After installation, reboot and restore the previous usable state with sentinel data intact.
- **Watch for:** Unclear write boundaries or an incomplete restore.
- **Gate:** `FQA-F2`.

## F3 — Package integration & updates

**Outcome:** Coordinate host changes through a versioned package interface.

- **Entry:** F2 signed off; package contract and compatible dependency revisions available.
- **Exit:** Inspect plans, apply a host change, recover from interruption, and prove foreign files stay out of host ownership.
- **Watch for:** Package records and host snapshots disagree.
- **Gate:** `FQA-F3`.

## F4 — Profiles & portability

**Outcome:** Manage optional profiles with one generic engine and portable ZIPs.

- **Entry:** F3 signed off; profile ownership and archive contracts reviewed.
- **Exit:** Exercise zero, selected, shared and all-67 plans. Round-trip single, selected and all archives locally, preserving personal settings and reporting conflicts.
- **Watch for:** Installed capability mistaken for permission to activate services.
- **Gate:** `FQA-F4`.

## F5 — Hardware & deployment

**Outcome:** Establish compatibility by deployment and device class.

- **Entry:** F4 signed off; test targets, access and evidence obligations agreed.
- **Exit:** Publish separate VM, physical and cloud results for the agreed matrix, including headless operation, optional desktop fallback and explicit unsupported cases.
- **Watch for:** Untested devices or skipped accessibility paths counted as supported.
- **Gate:** `FQA-F5`.

## F6 — Release readiness

**Outcome:** Decide whether a scoped candidate can enter a release process.

- **Entry:** F5 signed off; candidate revision, permitted redistribution and support owner identified.
- **Exit:** Review provenance, restore instructions, upgrade evidence, support exclusions, maintenance capacity and outstanding defects. Record a go or hold decision.
- **Watch for:** An unapproved release or unsupported maintenance promise.
- **Gate:** `FQA-F6`.

## Maintaining a milestone

Search open and closed milestones by exact code and title. Use the existing GitHub number if it matches. Record the goal, exit criteria and gate in the description. Leave the due date unset until an owner commits to it. If scope changes, preserve the original decision and record moved requirements with approval, not just a changed progress percentage.

Give a task or gate one native milestone. Long-running roadmap containers can remain unassigned. For each phase, reconcile the [gate evidence](../delivery/acceptance-gates.md), unresolved tasks and approved deferrals before closing the milestone. A sign-off does not authorize a Git tag or software publication. Follow [VERSIONING.md](../../../../VERSIONING.md) for any separately approved release.
