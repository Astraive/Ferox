#!/usr/bin/env python3
"""Exercise the opt-in hooks through real Git operations in a temporary repository."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1]
CLAUDE = "Co-authored-by: Claude <noreply@anthropic.com>"


class HookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ferox hook fixtures ")
        self.addCleanup(self.temp.cleanup)
        outer = Path(self.temp.name)
        self.repo = outer / "checkout with spaces"
        self.repo.mkdir()
        self.env = os.environ.copy()
        for key in list(self.env):
            if key.startswith("GIT_"):
                del self.env[key]
        self.env.update(GIT_CONFIG_GLOBAL=str(outer / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.git("config", "--local", "user.name", "NeerajCodz")
        self.git("config", "--local", "user.email", "fixture@example.invalid")
        for directory in (".githooks", "scripts"):
            shutil.copytree(SOURCE / directory, self.repo / directory)
        (self.repo / ".gitignore").write_text("/.issues/\n", encoding="utf-8")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "fixture without opt-in hooks")

    def run_cmd(self, *argv, cwd=None, ok=True):
        result = subprocess.run(argv, cwd=cwd or self.repo, env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def git(self, *argv, **kwargs):
        return self.run_cmd("git", *argv, **kwargs)

    def install(self, *argv, **kwargs):
        return self.run_cmd("sh", str(self.repo / ".githooks" / "install.sh"), *argv, **kwargs)

    def write(self, path, contents, stage=True):
        dest = self.repo / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(contents, encoding="utf-8")
        if stage:
            self.git("add", "--", path)

    def test_opt_in_install_status_and_safe_uninstall(self):
        self.assertIn("not configured", self.install("--status"))
        self.install()
        self.install()
        self.assertEqual(self.git("config", "--local", "--get", "core.hooksPath").strip(), ".githooks")
        self.assertEqual(self.git("config", "--local", "--get", "user.name").strip(), "NeerajCodz")
        self.install("--uninstall")
        self.install("--uninstall")
        self.git("config", "--local", "--get", "core.hooksPath", ok=False)

    def test_do_not_replace_existing_hook_settings(self):
        self.git("config", "--global", "core.hooksPath", "global-custom")
        self.assertIn("preserved", self.install(ok=False))
        self.git("config", "--local", "--get", "core.hooksPath", ok=False)
        self.git("config", "--local", "core.hooksPath", "local-custom")
        self.assertIn("preserved", self.install(ok=False))
        self.install("--uninstall")
        self.assertEqual(self.git("config", "--local", "--get", "core.hooksPath").strip(), "local-custom")

    def test_commit_subject_ticket_and_author_trailer(self):
        self.install()
        self.write("README.md", "# Check\n")
        self.assertIn("TICKET-ID", self.git(
            "commit", "-m", "docs(hooks): malformed ID [rel-009]", ok=False))
        self.assertIn("Co-authored-by", self.git(
            "commit", "-m", "docs(hooks): mixed case trailer [FEROX-ROADMAP-001]",
            "-m", "Co-AuThOrEd-By: Another Author <fixture@example.invalid>", ok=False))
        self.git("commit", "-m", "docs(hooks): valid change [FEROX-ROADMAP-001]",
                 cwd=self.repo / "scripts")
        self.write("README.md", "# Follow-up\n")
        self.git("commit", "-m", "docs(hooks): allow a plain subject [usage notes]")

    def test_only_claude_may_be_coauthor(self):
        self.install()
        subject = "docs(hooks): record a co-author [HOOKS-001]"
        for message in (f"{subject}\n\n{CLAUDE}\n", f"{subject}\n\nDetails.\n\nRefs #1\n{CLAUDE}\n"):
            with self.subTest(message=message):
                self.git("commit", "--allow-empty", "-m", message)
                self.assertEqual(self.git("log", "-1", "--format=%B").strip(), message.strip())
        for tail in (f"{CLAUDE}\n{CLAUDE}", f"{CLAUDE}\nRefs #1", CLAUDE.replace("Claude", "Claude Model"),
                     CLAUDE.replace("anthropic.com", "example.invalid"), CLAUDE.lower(), "  " + CLAUDE,
                     f"Co-authored-by: Another Author <fixture@example.invalid>\n{CLAUDE}"):
            with self.subTest(tail=tail):
                self.assertIn(CLAUDE, self.git(
                    "commit", "--allow-empty", "-m", f"{subject}\n\n{tail}", ok=False))

    def test_coauthor_above_the_comments_of_an_editor(self):
        self.install()
        message = f"docs(hooks): record a co-author\n\n{CLAUDE}"
        self.git("commit", "--allow-empty", "-m", message)
        self.env["GIT_EDITOR"] = "true"
        self.write("README.md", "# Amended\n")
        self.git("commit", "--amend", "--verbose")
        self.assertEqual(self.git("log", "-1", "--format=%B").strip(), message)

    def test_json_reads_staged_blob_and_whitespace_check_runs(self):
        self.install()
        self.write("metadata.json", "{\n")
        self.write("metadata.json", '{"valid":true}\n', stage=False)
        self.assertIn("invalid UTF-8 JSON", self.git(
            "commit", "-m", "test(hooks): exercise staged JSON [HOOKS-001]", ok=False))
        self.git("add", "--", "metadata.json")
        self.write("readme.txt", "staged trailing whitespace  \n")
        self.assertIn("trailing whitespace", self.git(
            "commit", "-m", "test(hooks): exercise whitespace [HOOKS-001]", ok=False))

    def test_ignored_history_is_not_read_but_force_staging_it_is_rejected(self):
        self.install()
        self.write(".issues/private/issue.json", "{\n", stage=False)
        self.write("note.json", "{}\n")
        self.git("commit", "-m", "test(hooks): ignore local backlog [HOOKS-001]")
        self.git("add", "-f", "--", ".issues")
        self.assertIn("local backlog", self.git(
            "commit", "-m", "test(hooks): reject staged backlog [HOOKS-001]", ok=False))

    def test_markdown_requires_indexed_relative_target(self):
        self.install()
        self.write("docs/target.md", "# Target\n", stage=False)
        self.write("docs/source.md", "# Source\n\n[Target](target.md)\n")
        self.assertIn("target is not tracked or staged", self.git(
            "commit", "-m", "docs(hooks): verify relative links [HOOKS-001]", ok=False))
        self.git("add", "--", "docs/target.md")
        self.write("docs/source.md", "# Source\n\n[Target](target.md) and `[example](missing.md)`.\n")
        self.git("commit", "-m", "docs(hooks): verify relative links [HOOKS-001]")

    def test_selected_commit_checks_only_its_index_and_can_be_pushed(self):
        self.install()
        self.write("not-in-this-commit.json", "{\n")
        self.write("README.md", "# Scoped commit\n")
        self.git("commit", "-m", "docs(hooks): use an explicit path", "--", "README.md")
        remote = self.repo.parent / "bare upstream"
        self.run_cmd("git", "init", "--bare", "-q", str(remote))
        self.git("push", str(remote), "HEAD:refs/heads/main")
        out = self.run_cmd("git", "-C", str(remote), "show", "main:README.md")
        self.assertEqual(out, "# Scoped commit\n")
        self.assertIn("not-in-this-commit.json", self.git("diff", "--cached", "--name-only"))

    def test_pr_title_cli_matches_commit_policy(self):
        args = (sys.executable, str(SOURCE / "scripts" / "check-conventions.py"), "--title")
        self.run_cmd(*args, "chore(hooks): scope one change [FEROX-ROADMAP-001]")
        self.run_cmd(*args, "chore(hooks): add standalone checks")
        self.run_cmd(*args, "docs(hooks): mention notes [optional context]")
        self.run_cmd(*args, "docs(hooks): mention notes [on-call]")
        self.assertIn("TICKET-ID", self.run_cmd(
            *args, "docs(hooks): malformed ID [FND_009]", ok=False))
        self.assertIn("TICKET-ID", self.run_cmd(
            *args, "docs(hooks): line separator\u2028unexpected", ok=False))
        self.assertIn("TICKET-ID", self.run_cmd(*args, "chore: unscoped", ok=False))


if __name__ == "__main__":
    unittest.main()
