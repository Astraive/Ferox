# Pull request workflow

1. **Select one outcome.** Confirm the [issue is ready](../issues/issue-lifecycle.md), inspect current `main` and search open PRs for the same ID. Work on a short-lived branch such as `codex/boot-evidence-matrix`. Do not force-push another contributor’s work.
2. **Make reviewable commits.** Separate independently testable slices. Use `type(scope) : message`, for example `docs(boot) : define firmware evidence rows`. Use the authorized author and committer identity. The only co-author line permitted is `Co-authored-by: Claude <noreply@anthropic.com>`, as the last line of a commit message that Claude helped with.
3. **Open a PR against main.** Example title: `docs(boot): define firmware evidence rows [FND-002]`. Include the stable ID and actual issue URL, scope, exclusions, risk, rollback and exact verification. Use a non-closing reference while proof is pending.
4. **Request an independent review.** Check the actual patch, linked requirements, revision, untouched data and the limits of each result. A new commit invalidates the parts of an earlier review it changes. Separate hosted checks, VM evidence and hardware evidence.
5. **Merge normally.** Recheck the reviewed head, primary branch, required approvals, enforced checks and unresolved feedback. Use a merge commit, not squash or rebase. Verify that the merge reached `main` and contains the reviewed head.
6. **Verify before closing.** In the issue, map every criterion to the merged revision or approved record, test target, result and supporting link. Leave incomplete work open. After closure, read back the completed reason and refresh the project. For milestones follow the [independent gate process](acceptance-gates.md).

## Review example

A PR documents two boot paths. A reviewer can confirm that both rows have explicit success conditions and that unsupported hardware is called out. That closes a specification task only. An implementation issue still needs the actual image, artifact digest, firmware details and observed results.

For a docs-only PR, verify changed paths and links with exact case, validate any configuration and issue forms, and explain why runtime tests do not apply. Keep security details private per [SECURITY.md](../../../../SECURITY.md).
