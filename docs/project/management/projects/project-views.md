# Project views

These nine views are a target design for Ferox, not a count of existing tabs. Use the [registry](../../../../.github/project-management/project.json) as a starting point. Test filters against real issue URLs after saving; a view name alone does not verify its contents.

| View | Layout and grouping | Filter | Use |
| --- | --- | --- | --- |
| Master Roadmap | Board by Phase | `label:"kind:roadmap","kind:epic","kind:gate"` | Group workstreams and phase gates by Phase; monitor Status without requiring dates. |
| Development Board | Board by Status | `label:"kind:task"` | Move individual work items through implementation and verification. |
| Backlog | Table by Area | `status:Backlog` | Triage gaps in evidence, scope, ownership and sizing. |
| Epics | Table by Phase | `label:"kind:epic"` | Inspect child progress and workstream scope. |
| Milestones | Roadmap by Milestone | `label:"kind:gate"` | Compare gate windows to their prerequisite decisions. |
| Critical Path | Table by Phase | `label:"path:critical","priority:P0" -status:Done` | Inspect the longest known blocker chain alongside independent P0 items. |
| Blocked | Table by Area | `status:Blocked` | Review who can clear each dependency. |
| Quality Gates | Table by Phase | `label:"kind:gate"` | Inspect accepted evidence, failed rows and untested targets. |
| Repository Work | Table by Milestone | `repo:Astraive/Ferox` | Reconcile the repository issue list with project membership. |

## Validate the views

- **Master Roadmap** is a board, not a delivery calendar. Group work by Phase and show Status on each card. A continuing roadmap may have no delivery milestone. Keep the unassigned group visible.
- **Milestones** uses Start and Target only where approved. If undated gates do not appear, keep an equivalent table grouped by native milestone and use Quality Gates for the complete set.
- **Critical Path** includes P0 work as well as measured critical-path items. A P0 item alone does not prove it is on the longest chain. If the combined filter cannot represent the intended union, inspect each label separately.
- **Development Board** should show work items, not count roadmaps, epics and gates as implemented features. For the first image, filter further by `area:boot`, `area:image` or `platform:headless`. Separate `platform:vm` and `platform:bare-metal` before reporting device coverage.
- **Repository Work** shows items on the board, not missing items. Compare its issue URLs with the repository issue list to identify omissions. Check open and closed items separately.

For every saved view, record its actual layout, grouping, sort, filters and one expected inclusion or exclusion. Reopen it to verify persistence. Record unsupported settings and use a table fallback rather than changing unrelated views.
