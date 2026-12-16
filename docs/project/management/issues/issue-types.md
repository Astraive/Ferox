# Issue types

Classify two independent questions: **kind** describes the issue’s place in the work tree; **work type** describes the change. A boot regression is a task by kind and a bug by type. Separate labels preserve that distinction even if a native GitHub Issue Type is not available.

| Kind | When to use it | Work type and evidence |
| --- | --- | --- |
| `roadmap` | One continuing product scope index | `epic`; current phase, child workstreams and gate links |
| `epic` | A workstream with independently verifiable children | `epic`; outcome, entry and exit criteria, and exclusions |
| `task` | One decision, implementation, report or verification slice | Select the most precise non-epic type; attach the observed result |
| `gate` | Independent review of a milestone’s exit criteria | `test`; per-criterion record and explicit sign-off |

## Choose an atomic type

- **Research** compares alternatives and produces a reviewed decision, a constrained experiment or a documented reason to defer. A favored distribution base is not a requirement.
- **Feature** adds a capability; **enhancement** improves one; **task** covers a bounded integration. A profile preview and the actual system change need separate acceptance checks.
- **Bug** records a reproducible discrepancy; **performance** names the budget, baseline and test host. “Slow boot” without a comparable measurement needs triage.
- **Test** verifies an agreed behavior; **documentation** records a guide or specification. A documented recovery process is not proof that a restore worked.
- **Refactor**, **chore** and **maintenance** distinguish behavior-preserving work, repository upkeep and continuing compatibility. **Security** is for public defensive policy, not private incident details.
- **Duplicate** points to the surviving issue. Preserve unique evidence before closing without counting it as a delivery.

A subtask is an ordinary task with a parent. Split a task if two reviewers could accept different outcomes independently. Reuse the [label registry](issue-labels.md); do not invent a second vocabulary for the board.
