#!/usr/bin/env python3
"""Bring every object of the image input lock into a store. See docs/architecture/image-input-admission.md.

Fails, and names every object that is missing, unless the store holds exactly what the lock names. Nothing here
decides whether an object can be trusted.
"""
from pathlib import Path
import argparse
import json
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.acquire import Policy, Sources, Store, acquire  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import decode  # noqa: E402


def mirror(value: str) -> str:
    if not re.fullmatch(r"https://[^/\s]+(/\S*)?|http://(127\.0\.0\.1|localhost)(:\d+)?(/\S*)?", value):
        raise argparse.ArgumentTypeError("must be an https address")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock", type=Path, default=ROOT / "image/inputs.lock.json")
    parser.add_argument("--store", type=Path, required=True, help="keeps the objects for later runs")
    parser.add_argument("--preload", type=Path, action="append", default=[], metavar="DIR",
                        help="look here first for files with their own names; may be repeated")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--mirror", type=mirror, action="append", metavar="URL",
                       help="ask here, in the given order, and not at the addresses in the lock; same paths")
    where.add_argument("--offline", action="store_true", help="open no network connection")
    parser.add_argument("--attempts", type=int, default=Policy.attempts, help="for each source (default %(default)s)")
    parser.add_argument("--report", type=Path, help="write what was planned and what was observed as JSON")
    args = parser.parse_args()
    mirrors = () if args.offline else tuple(args.mirror) if args.mirror else None
    try:
        result = acquire(decode(args.lock.read_bytes()), Store(args.store), Sources(mirrors, tuple(args.preload)),
                         Policy(attempts=args.attempts), lambda line: sys.stderr.write(line + "\n"))
        if args.report:
            args.report.write_text(json.dumps(result.report(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    for item in result.unresolved:
        print(f"ERROR: {item}", file=sys.stderr)
    if not result.unresolved:
        print(f"{len(result.objects)} objects of {result.lock.identity} are in {args.store}")
    return 1 if result.unresolved else 0


if __name__ == "__main__":
    raise SystemExit(main())
