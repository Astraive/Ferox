#!/usr/bin/env python3
"""Check staged Ferox files without reading or changing unstaged work."""
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
import json
import os
import posixpath
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
GIT_ENV = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
DIFF_FLAGS = ("--no-ext-diff", "--no-textconv")
BACKLOG_FILES = {
    "publication-ledger.json",
    "publication-ledger.lock",
    "backlog-audit.json",
    "backlog-creation-ledger.json",
    "backlog-dependency-graph.md",
    "backlog-inventory.md",
    "backlog-requirement-traceability.md",
}
LINK = re.compile(r"(?<!\\)\[[^\]\n]*\]\(\s*(?:<([^>\n]*)>|([^()\s]+))(?=[\s)])")
TICK = chr(96)
FENCE = re.compile(rf"^ {{0,3}}([{TICK}]{{3,}}|~{{3,}})(.*)$")
INLINE = re.compile(rf"(?<![{TICK}])([{TICK}]+)(?![{TICK}]).*?(?<![{TICK}])\1(?![{TICK}])")


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, stdout=subprocess.PIPE,
                          env=GIT_ENV).stdout


def paths(data: bytes) -> list[bytes]:
    return data.split(b"\x00")[:-1] if data else []


def index() -> dict[str, tuple[bytes, str]]:
    files = {}
    for entry in paths(git("ls-files", "--stage", "-z")):
        metadata, raw_path = entry.split(b"\t", 1)
        mode, oid, stage = metadata.split()
        if stage == b"0":
            files[os.fsdecode(raw_path)] = mode, oid.decode("ascii")
    return files


def markdown_errors(path: str, text: str, tracked: set[str]) -> list[str]:
    errors = []
    fence = None
    for n, line in enumerate(text.splitlines(), 1):
        fence_match = FENCE.match(line)
        if fence is not None:
            if fence_match and fence_match[1][0] == fence[0] and len(fence_match[1]) >= len(fence) \
                    and not fence_match[2].strip():
                fence = None
            continue
        if fence_match:
            fence = fence_match[1]
            continue
        visible = INLINE.sub(lambda span: " " * len(span[0]), line)
        for match in LINK.finditer(visible):
            target = next(group for group in match.groups() if group is not None)
            if target.startswith(("/", "#")):
                continue
            try:
                url = urlsplit(target)
            except ValueError:
                errors.append(f"{path}:{n}: invalid Markdown link {target!r}")
                continue
            if not url.path or url.scheme or url.netloc:
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(url.path)))
            if resolved == ".." or resolved.startswith(("../", "/")):
                errors.append(f"{path}:{n}: relative link escapes the repository: {target!r}")
            elif resolved not in tracked:
                errors.append(f"{path}:{n}: link target is not tracked or staged: {target!r}")
    if fence is not None:
        errors.append(f"{path}: unclosed Markdown code fence")
    return errors


def main() -> int:
    try:
        whitespace = subprocess.run(["git", "-C", str(ROOT), "diff", *DIFF_FLAGS, "--cached", "--check", "--"], env=GIT_ENV)
        files = index()
        tracked = set(files) | {".", *(parent.as_posix() for path in files
                                      for parent in PurePosixPath(path).parents)}
        changed = paths(git("diff", *DIFF_FLAGS, "--cached", "--name-only", "--diff-filter=ACMRT", "-z", "--"))
        errors = []
        for raw_path in changed:
            path = os.fsdecode(raw_path)
            parts = PurePosixPath(path).parts
            if ".issues" in parts or parts[-1] in BACKLOG_FILES:
                errors.append(f"{path}: local backlog artifacts cannot be committed")
                continue
            mode, oid = files[path]
            suffix = PurePosixPath(path).suffix.lower()
            if suffix not in {".json", ".md"} or mode not in (b"100644", b"100755"):
                continue
            blob = git("cat-file", "blob", oid)
            try:
                text = blob.decode("utf-8-sig")
                if suffix == ".json":
                    json.loads(text)
                else:
                    errors.extend(markdown_errors(path, text, tracked))
            except (UnicodeError, json.JSONDecodeError) as error:
                kind = "JSON" if suffix == ".json" else "Markdown"
                errors.append(f"{path}: invalid UTF-8 {kind}: {error}")
    except (KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f"ERROR: could not validate Git's staged index: {error}", file=sys.stderr)
        return 2
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors or whitespace.returncode else 0


if __name__ == "__main__":
    raise SystemExit(main())
