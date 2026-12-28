#!/usr/bin/env python3
"""Check the table of test targets, and ask it one question. It approves nothing and writes nothing.

See docs/architecture/hardware-targets.md.
"""
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import admission  # noqa: E402
from ferox_image.documents import Refusal, parse_json  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", type=Path, default=ROOT / "docs/project/evidence/targets.json")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("list", help="every target and its status (the default)")
    command = commands.add_parser("verdict", help="what is known about one function of one target")
    command.add_argument("target")
    command.add_argument("function")
    command.add_argument("--receipt", type=Path, help="a verification receipt; without it the answer is Not run")
    for name, text in (("intake", "is a request for a real computer or a cloud complete enough to ask the owner?"),
                       ("share", "may this record leave the lab?")):
        commands.add_parser(name, help=text).add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        table = admission.decode(args.table.read_bytes())
        if args.command == "verdict":
            answer = admission.verdict(table, args.target, args.function,
                                       parse_json(args.receipt.read_bytes()) if args.receipt else None)
        elif args.command in ("intake", "share"):
            check = admission.intake if args.command == "intake" else admission.shareable
            answer = check(table, parse_json(args.file.read_bytes()))
        else:
            for row in table["targets"].values():
                print(f"{row['status']:<9} {row['modality']:<9} {row['class']:<12} {row['id']}")
            return 0
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
