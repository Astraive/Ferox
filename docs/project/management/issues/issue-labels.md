# Issue labels

The [label registry](../../../../.github/project-management/labels.json) defines the desired names, color values and descriptions. Check [live labels](https://github.com/Astraive/Ferox/labels) before applying them. Preserve unrelated labels and their history. A label is not a Git tag, a release or a hardware certification.

## Assignment rules

After triage choose **one each** of priority, size, kind, type and area. Assign all applicable platforms, or `platform:all` on its own. Use the labels as the source for matching project fields. A new issue awaiting triage can have gaps; keep it out of Ready.

- A boot-path decision might be `priority:P1`, `size:M`, `kind:task`, `type:research`, `area:boot`, `platform:vm` and `platform:headless`.
- A phase gate uses `kind:gate`, `type:test` and `area:quality`. Its size describes review work, not the sum of the milestone.
- Add `path:critical` only from an evaluated dependency graph. Use `breaking` when a profile or system interface needs migration. Keep repository defaults for intake where useful; for example, triage a default `bug` into the managed `type:bug` family.
- Reconcile exact spelling, six hexadecimal color digits and descriptions before changing an existing entry. If a published label has a different meaning, report the difference before any rename or deletion.

## Priority

| Label | Color | Assignment |
| --- | --- | --- |
| `priority:P0` | `#B60205` | Blocks an exit criterion or risks data loss, loss of access or an unsafe image. |
| `priority:P1` | `#D93F0B` | Required for an agreed phase outcome or a high-impact compatibility decision. |
| `priority:P2` | `#1D76DB` | Planned improvement with a safe, documented alternative. |
| `priority:P3` | `#64748B` | Optional polish or deferred improvement outside current exit criteria. |

## Size

| Label | Color | Assignment |
| --- | --- | --- |
| `size:S` | `#DDF4FF` | One person-day or less. |
| `size:M` | `#80C8FF` | Over one and up to three person-days. |
| `size:L` | `#3388D7` | Over three and up to five person-days. |
| `size:XL` | `#123D72` | Roadmap or epic only. Split implementation before marking it ready. |

## Kind

| Label | Color | Assignment |
| --- | --- | --- |
| `kind:roadmap` | `#24292F` | The top-level scope, evidence and phase index. |
| `kind:epic` | `#563D7C` | Workstream grouping independently verifiable outcomes. |
| `kind:task` | `#0052CC` | One outcome with a test or a reviewed decision. |
| `kind:gate` | `#A40E26` | Independent phase sign-off, not a feature or release. |

## Work type

| Label | Color | Assignment |
| --- | --- | --- |
| `type:epic` | `#7353BA` | Plan and coordinate a workstream or roadmap. |
| `type:feature` | `#7353BA` | Add a capability for the user or administrator. |
| `type:task` | `#7353BA` | Implement a bounded internal change or integration. |
| `type:bug` | `#B60205` | Observed result conflicts with a stated Ferox behavior. |
| `type:enhancement` | `#7353BA` | Improve an existing capability. |
| `type:chore` | `#7353BA` | Routine repository or tooling change. |
| `type:documentation` | `#7353BA` | Change a guide, specification or decision record. |
| `type:test` | `#7353BA` | Exercise a requirement or independently review an acceptance gate. |
| `type:research` | `#7353BA` | Compare options and record a decision with supporting evidence. |
| `type:security` | `#7353BA` | Public defensive policy or hardening work. Report vulnerabilities privately. |
| `type:refactor` | `#7353BA` | Reorganize internals without changing supported behavior. |
| `type:performance` | `#7353BA` | Measure or improve a specified resource budget. |
| `type:maintenance` | `#7353BA` | Maintain compatibility or an existing support commitment. |
| `type:duplicate` | `#7353BA` | Retain a pointer to the canonical report without claiming a delivery. |

## Area

| Label | Color | Assignment |
| --- | --- | --- |
| `area:foundation` | `#096B68` | Decisions, support boundaries and the build baseline. |
| `area:image` | `#096B68` | Source inputs, minimal image contents and build reproducibility. |
| `area:boot` | `#096B68` | Firmware paths, startup and access to the recovery console. |
| `area:installer` | `#096B68` | Installation plans and explicit storage consent. |
| `area:recovery` | `#096B68` | Rollback boundaries, interrupted operations and data preservation. |
| `area:updates` | `#096B68` | Version transitions and coordinated system change. |
| `area:package-integration` | `#096B68` | The host side of the package engine contract. |
| `area:profiles` | `#096B68` | Manifest lifecycle, shared ownership and composition. |
| `area:portability` | `#096B68` | Local profile export, ZIP import and offline operation. |
| `area:hardware` | `#096B68` | Driver, kernel and device compatibility evidence. |
| `area:provisioning` | `#096B68` | Headless, server and cloud provisioning. |
| `area:desktop` | `#096B68` | Optional desktop integration and fallback. |
| `area:quality` | `#096B68` | Acceptance evidence, test matrices and independent sign-off. |
| `area:release-engineering` | `#096B68` | Release policy, artifact provenance and support windows. |
| `area:registry` | `#096B68` | Optional profile discovery and provenance. |
| `area:configuration` | `#096B68` | Explicit host policy, defaults and manual administration. |
| `area:documentation` | `#096B68` | Operator guides and product traceability. |
| `area:accessibility` | `#096B68` | Accessible installation, management and recovery. |
| `area:licensing` | `#096B68` | Redistribution and third-party component eligibility. |
| `area:performance` | `#096B68` | Measured boot time, resource use and runtime overhead. |
| `area:privacy` | `#096B68` | Opt-in behavior, data handling and redaction. |

## Platform

| Label | Color | Assignment |
| --- | --- | --- |
| `platform:all` | `#4861A4` | Applies across all declared targets. Do not combine with narrower labels. |
| `platform:linux` | `#4861A4` | Linux host behavior independent of firmware or deployment. |
| `platform:headless` | `#4861A4` | No graphical desktop or display required. |
| `platform:desktop` | `#4861A4` | Workstation or graphical user session. |
| `platform:vm` | `#4861A4` | Virtual machine evidence, not physical-device proof. |
| `platform:bare-metal` | `#4861A4` | Physical device or firmware evidence. |
| `platform:cloud` | `#4861A4` | Cloud image or provisioning path. |
| `platform:cli` | `#4861A4` | Terminal and command-line workflows. |

## Critical path

| Label | Color | Assignment |
| --- | --- | --- |
| `path:critical` | `#B60205` | Work on an effort-weighted longest hard-dependency chain to a gate. |

## Modifiers

| Label | Color | Assignment |
| --- | --- | --- |
| `breaking` | `#B91C1C` | Requires a documented compatibility and migration decision. |
| `dependencies` | `#64748B` | Dependency update requiring review. |
| `github_actions` | `#64748B` | Changes to the GitHub Actions configuration or pinned actions. |
