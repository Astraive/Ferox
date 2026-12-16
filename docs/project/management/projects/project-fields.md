# Project fields

Use GitHub’s native fields first. The issue owns its labels, milestone and assignee. The project owns scheduling and workflow state. Do not create a custom field shadowing the native Repository or Milestone.

## Target mapping

| Field | Representation | Source and review rule |
| --- | --- | --- |
| Title, Repository | Native | Keep the stable ID in the title. Display the repository’s actual name. |
| Assignees, Labels, Milestone | Native | Assign on the issue. A missing milestone cannot be repaired by setting Phase alone. |
| Parent issue, Sub-issues progress | Native where available | Inspect the child list. A closed child can be a duplicate or an incomplete acceptance. |
| Status | Single select | Backlog, Ready, In Progress, In Review, Blocked, Done. Verification is a checkpoint during In Review. |
| Priority | Single select | P0, P1, P2, P3 from the exact `priority:*` label. |
| Size | Single select | S, M, L, XL from `size:*`; XL is for containers only. |
| Work type | Single select | Capitalized `type:*` value, e.g. Research. Distinct from GitHub’s native issue type. |
| Kind | Single select | roadmap, epic, task or gate from `kind:*`. |
| Area | Single select | The owning `area:*` suffix. A request touching the installer and recovery still needs one primary owner. |
| Platform | Multi-value where supported | Keep all applicable `platform:*` labels. Do not reduce VM and bare-metal scope to a single choice. |
| Phase | Single select | F0 through F6, derived from the native milestone’s code. |
| Blocked | Single select | Yes when a hard prerequisite is outstanding, No after review. Keep status and the blocker note consistent. |
| Effort | Number | Remaining work in person-days. Leave unknown estimates blank. Report container totals separately. |
| Target release | Text | Optional, only after explicit release planning. It is not a Git tag. |
| Start, Target | Dates | Approved schedule only. Leave unscheduled work undated. |

## Field check

For a pending F0 research ticket, the title contains its stable ID, Milestone is the F0 milestone, Phase is F0, Kind is task and Work type is Research. The item can still be Backlog with no dates. A missing project field is a configuration gap, not a reason to alter valid issue labels. When a single-valued family has conflicting labels, keep the item out of Ready and have triage resolve the conflict.

See the [field options](../../../../.github/project-management/project.json) and [label names](../issues/issue-labels.md) for exact spelling.
