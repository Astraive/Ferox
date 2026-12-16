#!/usr/bin/env python3
"""Opt into Ferox hooks without replacing another Git hook path."""
from pathlib import Path
import argparse
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
KEY = "core.hooksPath"
FEROX_HOOK_PATH = b".githooks"


def git(*args: str, allow_absent: bool = False) -> bytes:
    result = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True)
    if allow_absent and result.returncode == 1 and not result.stderr:
        return b""
    result.check_returncode()
    return result.stdout


def get_paths(*scope: str) -> list[bytes]:
    values = git("config", *scope, "--null", "--get-all", KEY, allow_absent=True)
    return values.split(b"\x00")[:-1] if values else []


def display(paths: list[bytes]) -> str:
    return ", ".join(repr(os.fsdecode(path)) for path in paths)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    try:
        top_level = git("rev-parse", "--show-toplevel").rstrip(b"\r\n")
        if Path(os.fsdecode(top_level)).resolve() != ROOT:
            print("ERROR: hook installer must belong to the Git repository root.", file=sys.stderr)
            return 2
        local = get_paths("--local")
        effective = get_paths()
        if args.status:
            if local:
                print(f"Repository-local {KEY}: {display(local)}")
            elif effective:
                print(f"Repository-local {KEY} not configured; other settings: {display(effective)}")
            else:
                print(f"Repository-local {KEY} not configured; using Git's default.")
        elif args.uninstall:
            if local == [FEROX_HOOK_PATH]:
                git("config", "--local", "--unset", KEY)
                print(f"Removed repository-local {KEY}.")
            elif local:
                print(f"Existing repository-local {KEY} preserved: {display(local)}")
            else:
                print(f"Repository-local {KEY} not configured.")
        elif local == [FEROX_HOOK_PATH] and effective[-1:] == [FEROX_HOOK_PATH]:
            print("Ferox hooks are already configured for this repository.")
        elif local or effective:
            print(f"ERROR: existing {KEY} preserved: {display(effective or local)}", file=sys.stderr)
            return 1
        else:
            git("config", "--local", KEY, os.fsdecode(FEROX_HOOK_PATH))
            print(f"Configured repository-local {KEY} = .githooks")
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"ERROR: could not configure Git hooks: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
