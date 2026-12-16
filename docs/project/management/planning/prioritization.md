# Prioritization

Rank work by the cost of getting it wrong and the next decision it unlocks. The [product priority order](../../../product/vision.md#81-product-engineering-priorities) puts package freedom, manual control and recovery ahead of convenience. It is not a calendar or an instruction to ignore dependencies.

| Priority | Decision test | Ferox example |
| --- | --- | --- |
| P0 | A phase cannot safely proceed, or a credible failure risks data or access | A restore leaves the installed system unbootable. |
| P1 | Required capability or material uncertainty in the agreed scope | Define the first firmware and console test matrix. |
| P2 | Planned improvement with a documented safe alternative | Add an optional view of an already inspectable profile plan. |
| P3 | Optional refinement outside the current exit criteria | Reorder nonessential catalog filters. |

Record the reason, affected target and available fallback. A task is not P0 solely because it has a dependency. Revisit priority when a test changes the impact assessment.

## Estimate without manufacturing a deadline

Size one independently reviewable outcome, including verification and docs: S is up to one person-day, M is more than one and up to three, L is more than three and up to five. Split larger implementation into separate outcomes. Reserve XL for a roadmap or epic. Estimate gate review separately from its inputs.

Effort is a numeric estimate of remaining person-days. Count shared work once. A three-day wait for hardware is a blocker, not automatically three days of effort. Leave unknown effort blank rather than using zero.

## Critical path to a gate

1. Build a graph of unfinished atomic work and gate reviews using only hard prerequisites. Exclude container rollups, inverse links and soft relationships.
2. Stop on a cycle, missing dependency or unknown effort on a candidate path. Record the uncertainty before ranking it.
3. For each task, add its remaining effort to the largest predecessor total. Trace every tied maximum back from the target gate. Use `path:critical` for those items only.
4. Recompute after changing scope, estimates or accepted evidence. Keep P0 risk separate from schedule impact.

Example: two independent decisions estimated at one and three days feed a one-day review. The longest estimated chain is four person-days, not five. It is not a promise of completion in four calendar days.
