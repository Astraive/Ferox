#!/usr/bin/env python3
"""Look into a finished ISO. See docs/architecture/clean-builds.md.

    image-contents.py describe --iso ISO --built ROOT --unpacked ROOT --epoch N --output contents.json.gz
        check the medium against image/media-layout.json and its root against the one it was made from (needs root)
    image-contents.py verify DIR [--lock LOCK]
        check the files of a build result against its receipt, and the receipt against the input lock
    image-contents.py compare DIR DIR [--output REPORT]
        compare two results; exit status 0 only when both were built independently and have the same bytes
"""
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import candidate, contents, inventory  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

SHOWN = 40


def describe(args) -> int:
    layout = contents.read_layout((ROOT / "image/media-layout.json").read_bytes())
    result = contents.describe(args.iso, layout, inventory.take(args.built), inventory.take(args.unpacked), args.epoch)
    contents.write(result, args.output)
    media = result["media"]
    print(f"one packed root with {len(result['root']['paths'])} paths, {len(result['loader'])} boot files, "
          f"medium {media['identity']}")
    return 0


def verify(args) -> int:
    receipt = candidate.verify(args.directory, decode(args.lock.read_bytes()) if args.lock else None)
    print(f"{receipt['image']['filename']} is the image of its receipt: sha256 {receipt['image']['sha256']}")
    print(f"inputs: {receipt['inputs']['lock']['identity']}, source {receipt['source']['revision']}, "
          f"{receipt['architecture']} for {', '.join(receipt['firmware'])}; {receipt['status']}")
    return 0


def compare(args) -> int:
    sides = [candidate.evidence(directory) for directory in args.directories]
    report = contents.compare(sides[0][1], sides[1][1], (sides[0][0], sides[1][0]))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for build in report["builds"]:
        print(f"build {build['id']}: root {build['root']}, image {build['image']}")
    for name, rows in report["layers"].items():
        print(f"{name}: {len(rows)} differences")
        for row in rows[:SHOWN]:
            print(f"  {json.dumps(row)}")
    print(f"{report['status']}; first layer that differs: {report['firstLayer']}; gate: {report['gate']}")
    return 0 if report["status"] == "reproduced" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("describe")
    for name in ("--iso", "--built", "--unpacked", "--output"):
        command.add_argument(name, type=Path, required=True)
    command.add_argument("--epoch", type=int, required=True)
    command.set_defaults(run=describe)
    command = commands.add_parser("verify")
    command.add_argument("directory", type=Path)
    command.add_argument("--lock", type=Path, default=ROOT / "image/inputs.lock.json")
    command.set_defaults(run=verify)
    command = commands.add_parser("compare")
    command.add_argument("directories", type=Path, nargs=2)
    command.add_argument("--output", type=Path)
    command.set_defaults(run=compare)
    args = parser.parse_args()
    try:
        return args.run(args)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
