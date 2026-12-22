#!/usr/bin/env python3
"""Show, make or compare the locked inputs of the Ferox image. See docs/architecture/image-input-lock.md.

  show LOCK                       check a lock and print its identity
  write --indexes DIR --output F  make a lock from image/inputs.json; needs pacman and DIR/REPOSITORY.db
  compare REVIEWED PROPOSED       print what differs; fails when the identity differs
"""
from collections import Counter
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import resolve  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import TARGETS, decode, reconcile, serialize  # noqa: E402

PROFILE = ROOT / "image/profile"


def requested() -> dict[str, tuple[str, ...]]:
    lines = (PROFILE / "packages.x86_64").read_text(encoding="utf-8").splitlines()
    return {"build": resolve.BUILD_PACKAGES,
            "image": tuple(line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#"))}


def signature_policy() -> str:
    return re.search(r"^SigLevel = (.+)$", (PROFILE / "pacman.conf").read_text(encoding="utf-8"), re.MULTILINE)[1]


def recipe_at(revision: str) -> dict[str, str]:
    """Identify the recipe by a commit, and take its bytes from that commit instead of the checkout."""
    def git(*arguments):
        return subprocess.run(["git", "-C", ROOT, *arguments], check=True, stdout=subprocess.PIPE).stdout

    commit = git("rev-parse", "--verify", f"{revision}^{{commit}}").decode().strip()
    return {"revision": f"git-sha1:{commit}",
            "digest": "sha256:" + hashlib.sha256(git("show", f"{commit}:{resolve.RECIPE}")).hexdigest()}


def write(args) -> None:
    inputs = json.loads(args.inputs.read_text(encoding="utf-8"))
    snapshot = resolve.pinned_snapshot(inputs)
    contents = {index.repository: (args.indexes / f"{index.repository}.db").read_bytes() for index in snapshot.indexes}
    names = requested()
    resolved = {target: resolve.pacman_resolve(PROFILE / "pacman.conf", contents, names[target]) for target in TARGETS}
    lock = resolve.build_lock(inputs, contents, names, resolved, recipe_at(args.recipe_revision), signature_policy())
    # The output only appears once it is complete and has passed every check.
    part = args.output.with_name(args.output.name + ".part")
    part.write_bytes(serialize(lock))
    os.replace(part, args.output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    show = commands.add_parser("show")
    show.add_argument("lock", type=Path)
    make = commands.add_parser("write")
    make.add_argument("--inputs", type=Path, default=ROOT / "image/inputs.json")
    make.add_argument("--indexes", type=Path, required=True)
    make.add_argument("--recipe-revision", default="HEAD")
    make.add_argument("--output", type=Path, required=True)
    compare = commands.add_parser("compare")
    compare.add_argument("reviewed", type=Path)
    compare.add_argument("proposed", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "write":
            write(args)
        elif args.command == "show":
            lock = decode(args.lock.read_bytes())
            counts = {target: sum(package.target == target for package in lock.packages) for target in TARGETS}
            statuses = Counter(item.redistribution for item in (*lock.artifacts, *lock.packages))
            print(f"identity        {lock.identity}\n"
                  f"architecture    {lock.architecture}\n"
                  f"snapshot        {lock.snapshot.alias} {lock.snapshot.identity}\n"
                  f"recipe          {lock.recipe.revision}\n"
                  f"packages        {counts['image']} in the image, {counts['build']} for the build\n"
                  f"redistribution  {', '.join(f'{count} {status}' for status, count in sorted(statuses.items()))}")
        else:
            result = reconcile(decode(args.reviewed.read_bytes()), decode(args.proposed.read_bytes()))
            print("\n".join((f"{result.state}: {result.reviewed} -> {result.proposed}", *result.changes)))
            return result.state != "reviewed"
    except (Refusal, OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        prefix = "" if isinstance(error, Refusal) else f"{type(error).__name__}: "
        print("\n".join(f"ERROR: {prefix}{line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
