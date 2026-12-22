#!/usr/bin/env python3
"""Verify the acquired inputs and hand them to a build. See docs/architecture/image-input-admission.md.

  admit --store DIR --output NEW   check everything the lock names, then make the input directory, all or nothing
  check DIRECTORY                  check an input directory again, right before it is used

Opens no network connection. scripts/acquire-image-inputs.py fills the store.
"""
from pathlib import Path
import argparse
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.acquire import Store  # noqa: E402
from ferox_image.admit import admit, check, publish  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import decode  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock", type=Path, default=ROOT / "image/inputs.lock.json")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("admit")
    make.add_argument("--store", type=Path, required=True)
    make.add_argument("--output", type=Path, required=True, help="must not exist")
    make.add_argument("--report", type=Path, help="write every state and proof as JSON, also after a refusal")
    again = commands.add_parser("check")
    again.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        lock = decode(args.lock.read_bytes())
        if args.command == "check":
            print(f"{check(lock, args.directory)} files in {args.directory} are the admitted inputs of {lock.identity}")
            return 0
        store = Store(args.store)
        admission = admit(lock, store, lambda line: print(line, file=sys.stderr))
        if args.report:
            args.report.write_text(json.dumps(admission.report(), ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")
        publish(admission, store, args.output)
        print(f"{len(admission.inputs)} inputs of {lock.identity} are admitted in {args.output}")
    except (Refusal, OSError, subprocess.SubprocessError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
