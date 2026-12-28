# Opt-in local Git hooks

Ferox's hooks are based on [AsciiWall's local hook design](https://github.com/Astraive/asciiwall/tree/bc538e093e8dd6e885ab07a170ef99b5d92ca1f0/.githooks), with Ferox's optional ticket suffix and this repository's staged-only checks.

- **Pre-commit** checks staged changes for whitespace errors and accidentally staged local backlog artifacts. It checks UTF-8 JSON, Markdown fences, and relative targets in ordinary inline Markdown links against Git's index. It doesn't resolve remote URLs, check anchor fragments, consult the local backlog, or read unstaged changes.
- **Commit message** requires a Conventional Commit type, a lowercase kebab-case scope, and a message. Use a trailing stable **[TICKET-ID]** when working on an issue. Standalone changes may omit the ticket. The only co-author line permitted is `Co-authored-by: Claude <noreply@anthropic.com>`, written exactly so and as the last line. Any other is rejected regardless of case. The hook neither injects nor updates author identity.

Examples:

```text
chore(git): add opt-in repository hooks
docs(image): clarify the evidence matrix [FND-002]
```

The checks are read-only. They don't contact GitHub, stage files, edit a message, or rewrite history. They don't change branch protection or enforce a server-side policy.

## Install, inspect, or uninstall

Git and Python 3.12+ must be on PATH. Use a POSIX shell on Linux or macOS, or Git Bash on Windows. An unusable Python launcher is ignored if another qualifying executable is available.

From a Ferox checkout:

```sh
sh .githooks/install.sh
sh .githooks/install.sh --status
sh .githooks/install.sh --uninstall
```

The installer only writes the repository-local Git setting `core.hooksPath`. Installation refuses to override a different local or effective hook path; uninstall only removes the single setting used by Ferox. No global settings, existing Git hooks, or author or signing settings are changed. Linked Git worktrees share repository-local configuration. An existing effective worktree or command-line override remains in effect.

## Run checks without installing

```sh
python3 scripts/check-repository.py
python3 scripts/check-conventions.py --title 'chore(git): add opt-in repository hooks'
python3 scripts/test-git-hooks.py
```

The tests use fresh temporary Git repositories, including a local bare remote. Nothing is committed or pushed to your working repository during the tests.
