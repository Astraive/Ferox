# Acceptance gates

Use one `FQA-Fn` issue per [milestone](../planning/milestones.md). It checks a bounded set of claims, not whether all cards look green. A person responsible for implementation supplies the records. An independent reviewer checks the evidence. The project owner records the final decision.

## Decision record

| Required field | Record |
| --- | --- |
| Scope | Gate ID, milestone, applicable requirements, exclusions and changes since the last review |
| Identity | Source revision, artifact digest where applicable, build input versions and target configuration |
| Procedure | Test or review method, preconditions, expected result, observed result and sanitized receipt |
| Coverage | One verdict for each declared target and criterion; link the responsible task and revision |
| Exceptions | Impact, reason, follow-up, accountable owner, review trigger and approval, if eligible |
| Sign-off | Maintainer, independent reviewer, owner, decision and date actually observed |

Record **Pass**, **Fail**, **Not run**, or **Not applicable** per row. Not applicable requires a reviewed scope reason. A required row that was not run stays open. Deferral is a documented scope decision, never a fabricated pass. Do not waive unresolved P0, data-loss, privacy, security or recovery failures.

## What qualifies as evidence?

- **F0:** Accepted design records for inputs, target matrix and package ownership, plus a checked issue and project mapping. No ISO or hardware claim is implied.
- **F1:** Identify the actual Ferox image and firmware. For each target, preserve a boot trace ending at a usable console. A reference distribution boot tests the lab, not Ferox.
- **F2–F3:** On a disposable target, compare the before and after state of unrelated data, the boot choice and ownership records. A filesystem snapshot alone does not prove coordinated rollback.
- **F4:** Inspect plans with zero, overlapping and all profiles. Record conflict handling, retained explicit installs, service consent and local ZIP import cancellation. Do not attach personal settings or archives with secrets.
- **F5–F6:** Record physical-device results separately from virtual targets. A release review additionally needs provenance, a maintenance owner, support scope and tested recovery instructions. No automatic publication follows.

## Decide and recheck

Choose **Hold** when a required record is missing or fails. Name the smallest condition that would change that decision and link its owner. Choose **Go** only when the scoped evidence is accepted and all required sign-offs are present. Record the decision in the gate issue, verify closure and update dependent work. If the artifact changes, identify affected rows and repeat them before relying on the earlier decision.
