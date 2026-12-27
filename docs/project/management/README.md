# Ferox project management

Ferox starts with one minimal Linux system. An issue about booting that system must say what reached a console; an issue about recovery must say what survived a restore. A successful build cannot stand in for either result.

This guide describes how to plan and verify Ferox work. It is not a report of live project settings, tested hardware, or released software. The [product vision](../../product/vision.md), [ownership boundaries](../../architecture/ecosystem-architecture.md) and [profile catalog](../../profiles/profile-catalog.md) define the product. Keep [engineering naming rules](../../standards/naming-conventions.md) separate.

Start with the [Ferox roadmap](https://github.com/Astraive/Ferox/issues/3), [foundation epic](https://github.com/Astraive/Ferox/issues/4) and [first acceptance gate](https://github.com/Astraive/Ferox/issues/8). These records track decisions, not shipped capabilities.

## Start with the task

| I need to… | Read |
| --- | --- |
| File or triage a report | [Issue structure](issues/issue-structure.md), [types](issues/issue-types.md), [labels](issues/issue-labels.md) |
| Start work or record a blocker | [Lifecycle](issues/issue-lifecycle.md), [dependencies](issues/issue-dependencies.md) |
| Configure the project | [Structure](projects/project-structure.md), [fields](projects/project-fields.md), [views](projects/project-views.md), [automation](projects/project-automation.md) |
| Plan a phase | [Roadmap and epics](planning/roadmap-and-epics.md), [milestones](planning/milestones.md), [prioritization](planning/prioritization.md), [ticket owners](planning/ticket-owners.md) |
| Review and close work | [Acceptance gates](delivery/acceptance-gates.md), [pull request workflow](delivery/pull-request-workflow.md), [receipts](delivery/verification-receipts.md), [evidence records](delivery/evidence-records.md), [boot fixtures](delivery/boot-fixtures.md) |

## Which record answers which question?

- **Why is this needed?** Cite the source section and release-independent requirement in the issue. Distinguish an agreed constraint from an open technical choice.
- **What is accepted?** The issue defines scope, testable criteria, hard blockers and evidence. Its stable ID is independent of the GitHub issue number.
- **Who is working on it?** The GitHub issue owns assignment, labels, parent and milestone. The project displays progress, effort and verification status.
- **Can the next phase start?** The gate records the independent decision. Neither a merged PR nor a full progress bar is sign-off.

Static definitions under [project configuration](../../../.github/project-management/) are the target model. Compare them with live records before applying changes. Keep unpublished issue payloads, access details and operator logs out of Git. Do not put private reports in the public backlog; follow [SECURITY.md](../../../SECURITY.md).
