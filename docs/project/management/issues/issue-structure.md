# Issue structure

Use `[ID] Verb + observable result`, for example **[FND-002] Define the minimum boot and recovery evidence matrix**. Search by exact ID and goal before allocating a number. A contributor can submit a report without an ID; triage assigns the next unused ID, edits the title and records a canonical link. Never recycle IDs or predict GitHub numbers.

## Required after triage

| Section | What to record |
| --- | --- |
| Metadata | Stable ID, repository, roadmap, parent, milestone, kind, work type, priority and reason, size, area, platforms, owner or unassigned |
| Outcome and sources | The user-visible result or decision; a link to the relevant requirement, design section or verified report |
| Scope | What changes, what stays untouched and any host writes requiring consent |
| Requirements | Numbered invariants, expected behavior and handling of unavailable prerequisites |
| Acceptance criteria | Checkboxes with observable outcomes and explicit negative cases |
| Verification plan | Fixture, target, commands or review method, expected records, environment limitations and cleanup |
| Relationships | Hard prerequisites, unblocks and related context, separately listed; use “none” where reviewed and empty |
| Evidence | PR, revision, result per criterion and reviewer. Mark unknown results “not run” until observed. |

## Worked example: a decision, not a boot claim

**[FND-002] Define the minimum boot and recovery evidence matrix**

- **Metadata:** Ferox / FEROX-ROADMAP-001 / FND-EPIC / F0; task, research, P1, M, foundation, headless and VM; unassigned.
- **Source:** [Deployment, reliability and compatibility](../../../product/vision.md#8-deployment-reliability-and-compatibility). A headless install must remain usable without a desktop.
- **In scope:** Define the first firmware, console, guest storage and hardware evidence rows. **Out:** running an installer, publishing an image or declaring support.
- **Requirements:** 1. Identify the artifact and firmware for each row. 2. State the expected checkpoint and how to record a failure. 3. Keep physical results separate from emulation.
- **Acceptance:** Each row has an owner role, target, stop condition and evidence location. A missing physical run is “not run,” never a passing VM row.
- **Verification:** Have a reviewer classify two synthetic receipts: a VM boot with a serial login and an unavailable physical target. Confirm that neither establishes hardware support.
- **Dependencies:** No prior decision needed for the matrix draft. Reconcile the approved base before F0 sign-off. **Unblocks:** FQA-F0. **Related:** FND-001.
- **Evidence:** Pending review; example data does not constitute a test run.

For a regression, add last known good revision, reproduction steps, expected versus observed behavior and a sanitized log excerpt. For an acceptance gate, use the [decision record](../delivery/acceptance-gates.md) instead of a generic completion checkbox.
