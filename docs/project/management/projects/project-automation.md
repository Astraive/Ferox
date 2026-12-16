# Project automation

Use the smallest automation that preserves evidence. This policy does not install Actions, grant project permissions or demonstrate that a workflow has been enabled.

| Event | Desired behavior | Check or fallback |
| --- | --- | --- |
| Issue created or updated | Auto-add open issues from `Astraive/Ferox` using the project’s repository selector and `is:issue is:open` | Verify membership by URL. Backfill pre-existing issues once; do not duplicate cards. |
| Item added | Set Backlog only when Status is empty | Leave reviewed work and blocked items untouched. |
| Label or milestone changed | Reconcile mapped fields using the [field table](project-fields.md) | If no approved integration exists, compare and update manually at triage. Missing labels are not default priorities. |
| Blocking dependency added | Record owner and resume condition; set Blocked and Blocked = Yes | A missing test device or approval also counts. Remove the flag only after checking the result. |
| PR opened or merged | Link the issue to the PR; move reviewable work to In Review and check the merged revision | A merge does not mean that an image booted, that a restore worked or that a phase passed. |
| Issue closed or reopened | Confirm the closure reason and acceptance record before marking Done. Reopen incomplete work into triage or Blocked. | Do not close an issue because a card moved to Done. Do not count duplicates or withdrawn requests as deliveries. |

## Operator checks

1. Inspect existing workflows, including any default merged-to-Done or status-to-close rules. Do not enable either as a shortcut. Record unsafe defaults for a separate approved correction.
2. Compare URLs, stable IDs, milestone numbers, and mapped field values before writing. A second run over unchanged records should produce zero edits.
3. Use an actual planned issue to verify import and field behavior. Do not create throwaway issues, close work or attach private logs just to test the workflow.
4. Record mismatches, denied operations and the fallback. An inaccessible board does not prevent writing an issue with scope and evidence.

GitHub documents the non-retroactive behavior of [project auto-add](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/adding-items-automatically). A workflow that adds future issues is not proof that existing issues are present.
