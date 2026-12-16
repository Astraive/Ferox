# Issue lifecycle

The GitHub issue stays open while work is pending. Status is the project’s working view of progress. It must never silently turn a merged patch into an acceptance decision.

| Status | Entry | Next action |
| --- | --- | --- |
| Backlog | Filed, imported or returned for clarification | Deduplicate, assign a stable ID and classify scope |
| Ready | Sources, target, criteria, tests and owner are clear; hard blockers verified; effort at most L for work items | Claim a single outcome and record the starting revision |
| In Progress | Owner has begun a bounded change or investigation | Record changed assumptions and evidence location |
| In Review | A reviewable PR or decision record is linked | Check scope, consent, tested targets and remaining gaps. Keep this status through verification. |
| Done | All required work is integrated, proof is accepted, and issue closure is read back | Check dependent tickets, then refresh the board |
| Blocked | A named prerequisite, approval, device or input is missing | Record blocker, owner, last check and exact resume condition |

## Verification checkpoint

Verification is a required step, not a seventh project status. Match each criterion to a result on the merged revision or approved decision record. Enter Done only after an independent reviewer accepts the evidence and the underlying issue is closed as completed.

## Exceptions and reversals

- For a blocked task, retain the prior working status in a comment. Recheck its prerequisites before resuming; do not restore Ready solely because a linked ticket closed.
- If a regression invalidates an accepted criterion, reopen with the failing revision and comparison. Return to Backlog or Blocked, link the earlier receipt and reassess any dependent gate.
- A roadmap or epic tracks its children. Never put a container in the execution queue as if it were an atomic task. A decision-only task can enter review without a software PR if the decision is durable and independently reviewed.
- Duplicates and declined proposals use a documented non-completion reason. Exclude them from delivery counts even if a default project workflow moves closed items to Done.

Example: a boot test reaches the serial console but the promised graphical fallback has no physical run. Record the console result and block the unverified criterion. Do not close a broader hardware ticket using the console proof.
