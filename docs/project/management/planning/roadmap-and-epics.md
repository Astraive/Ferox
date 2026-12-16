# Roadmap and epics

[FEROX-ROADMAP-001](https://github.com/Astraive/Ferox/issues/3) tracks one minimal, controllable Linux system. It does not promise a different edition for each workload. The top-level decision is whether a stated capability works on a stated target. The [product vision](../../../product/vision.md#9-decisions-and-scope-boundaries) distinguishes requirements from proposals.

## Workstream map

These are stable planning references, not generated issue numbers. Publish an epic when it has an accountable outcome and a first independently reviewable child. A roadmap can span milestones; do not make its closure a condition of the first gate.

| Workstream | Outcome and scope | First review point |
| --- | --- | --- |
| [FND-EPIC](https://github.com/Astraive/Ferox/issues/4) | Choose base inputs, evidence matrix and the host/package boundary. Do not preselect a distribution or root layout. | F0 |
| IMG-EPIC | Rebuild one minimal image and prove terminal access on each declared boot path. | F1 |
| INS-EPIC | Preview storage changes, preserve unrelated data and demonstrate recovery after an interrupted operation. | F2 |
| UPD-EPIC | Integrate a versioned package plan without letting a foreign root take ownership of host files. Reconcile recovery with update state. | F3 |
| PRF-EPIC | Use one profile engine for optional selection, ownership, conflict resolution and local ZIP transfer. | F4 |
| HW-EPIC | Distinguish observed device support from emulated behavior. Cover provisioning, headless operation and optional desktop fallback. | F5 |
| REL-EPIC | Review provenance, maintenance scope and upgrade/restore evidence before proposing a candidate. | F6 |

## First decision set

- [FND-001](https://github.com/Astraive/Ferox/issues/5): compare host bases and pin the required image input policy. Include source availability, licensing, update assumptions and the reason to reject alternatives.
- [FND-002](https://github.com/Astraive/Ferox/issues/6): approve a test matrix that separates VM firmware, physical hardware, headless and recovery evidence.
- [FND-003](https://github.com/Astraive/Ferox/issues/7): define preview, approval, result and recovery responsibilities between host management and the package engine.
- [FQA-F0](https://github.com/Astraive/Ferox/issues/8): independently verify those three records and project setup. Do not approve the phase merely because all FND tasks were closed.

## Traceability rules

Link each child to a requirement and a verifiable result. For [profiles](../../../profiles/profile-catalog.md), preserve six category totals (12, 15, 11, 10, 11 and 8). Track coverage in a versioned matrix, not 67 independent engines or 67 empty tickets. Test zero profiles, selected combinations and the full catalog plan. Preserve explicit user choices on removal. Installed capability is distinct from enabling services.

Keep manual administration possible without any profile. Track [local ZIP portability](../../../product/vision.md#52-portable-profile-zip-export-and-import-agreed-requirement) separately from registry availability. A manifest-only archive may still need a package source. Do not advertise an offline artifact bundle without proving its contents and redistribution rights.

The [ownership boundary](../../../architecture/ecosystem-architecture.md#boundaries) determines which issue to create. Track the host integration locally. Link an independent provider’s work as a dependency, not as a duplicate implementation task.
