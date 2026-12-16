# Project structure

**Target:** an organization-owned GitHub Project named **Ferox — Master Development Roadmap**, linked to [Astraive/Ferox](https://github.com/Astraive/Ferox). Use one issue per outcome, not separate board cards for every profile or firmware mode. Keep dependencies in their owning repositories and link them from a Ferox ticket.

The [project registry](../../../../.github/project-management/project.json) is desired configuration. A project name in a file is not proof the board exists. Record the observed project URL and item links after read-back, not a guessed project number.

## Initial setup or reconciliation

1. Search the organization’s open and closed projects by title. Inspect existing links on the repository’s Projects tab. If more than one project matches, resolve ownership before creating another.
2. Verify the signed-in operator can edit the intended organization project. Repository administration and project access are separate. Preserve access settings, collaborators and visibility unless explicitly approved.
3. Use an existing matching board, or create the approved blank project under the organization. Link the repository and confirm it appears on the repository’s Projects tab. Linking a project does not populate it.
4. Compare the [fields](project-fields.md), [views](project-views.md) and [automation policy](project-automation.md) to the live UI. Add missing configuration only after checking native fields and existing option values. Preserve unrelated fields, cards and views.
5. Add published issues by URL and reconcile stable IDs with issue numbers and project item IDs. Record what was applied, skipped or denied. Review the top-level roadmap, one atomic task and one gate after refreshing.
6. If a board edit is unavailable, keep the code, milestone, relationships and verification state in the issue. Record the missing operation instead of using a personal project or claiming a successful sync.

## What belongs on the board?

Roadmaps show the limits of the product. Epics group an ownership area. Atomic work holds decisions and testable changes. Gates independently accept each milestone. PRs are linked evidence, not additional units of delivery. Draft cards may hold an untriaged idea temporarily; replace them with a single published issue before scheduling.

GitHub guidance: [repository links](https://docs.github.com/en/issues/planning-and-tracking-with-projects/managing-your-project/adding-your-project-to-a-repository) and [project access](https://docs.github.com/en/issues/planning-and-tracking-with-projects/managing-your-project/managing-access-to-your-projects).
