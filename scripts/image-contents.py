#!/usr/bin/env python3
"""Look into a finished ISO. See docs/architecture/clean-builds.md.

    image-contents.py describe --iso ISO --frozen FILE --ledger FILE --packed SFS --unpacked ROOT --epoch N --output contents.json.gz
        check the medium against image/media-layout.json and its root, SFS unpacked, against the frozen inventory that it
        was made from, and add the ledger of where everything in it comes from (needs root)
    image-contents.py verify DIR [--lock LOCK]
        check the files of a build result against its receipt, and the receipt against the input lock
    image-contents.py compare DIR DIR [--output REPORT] [--receipt FILE]
        compare two results; exit status 0 only when both were built independently and have the same bytes
"""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import candidate, contents, inventory  # noqa: E402
from ferox_image.documents import Refusal, canonical_bytes  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

SHOWN = 40
PROCEDURE = ("scripts/image-contents.py", "image/ferox_image/contents.py", "image/ferox_image/inventory.py")


def describe(args) -> int:
    layout = contents.read_layout((ROOT / "image/media-layout.json").read_bytes())
    frozen = json.loads(gzip.decompress(args.frozen.read_bytes()))
    result = contents.describe(args.iso, layout, frozen, inventory.take(args.unpacked), args.epoch)
    contents.check_unpacked(result, args.packed)
    result["ledger"] = json.loads(args.ledger.read_bytes())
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
    print(f"pair: {report['pair']['status']}; not judged: {json.dumps(report['pair']['variance'])[:2000]}")
    for name, rows in report["layers"].items():
        print(f"{name}: {len(rows)} differences")
        for row in rows[:SHOWN]:
            print(f"  {json.dumps(row)}")
    print(f"{report['status']}; first layer that differs: {report['firstLayer']}; gate: {report['gate']}")
    if args.receipt:
        receipt = as_receipt(report, (sides[0][0], sides[1][0]))
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print("RECEIPT " + json.dumps(receipt))
    return 0 if report["status"] == "reproduced" else 1


def as_receipt(report: dict, receipts: tuple[dict, dict]) -> dict:
    """A verification receipt of the comparison. Its verdict is about these two builds and nothing else."""
    same, built = report["status"] == "reproduced", receipts[0]
    hosts = " and ".join(f"list {hashlib.sha256(canonical_bytes(one['tools']['host'])).hexdigest()[:16]}" for one in receipts)
    builds = "; ".join(f"build {one['id']} in root {one['root']}" for one in report["builds"])
    server, repository, run = (os.environ.get(name, "") for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    layers = ", ".join(f"{name} {len(rows)}" for name, rows in report["layers"].items())
    observation = {
        "capturedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": "Pass" if same else "Fail",
        "evidencePointer": f"{server}/{repository}/actions/runs/{run}, job log" if run else "the comparison report",
        "result": f"Two clean builds of lock {built['inputs']['lock']['identity']} and job {built['build']['job']}: {builds}. "
                  f"The images have the digests {' and '.join(one['image'] for one in report['builds'])}. Differences: {layers}.",
        "limitations": ["Two builds with the pinned build system on hosted Linux computers of one kind; another host "
                        "system, processor or file system was not tried.",
                        "The receipts of the two builds are compared by their inputs. Their times and random names differ."]}
    if not same:
        observation["rationale"] = f"{report['gate']}; the first layer that differs is {report['firstLayer']}"
    return {"schemaVersion": "1.0", "criterionId": "IMG-006/two-clean-builds", "source": {"revision": built["source"]["revision"]},
            "subject": {"kind": "image", "identity": built["image"]["filename"], "sha256": built["image"]["sha256"]},
            "target": {"id": "hosted-linux-builders", "modality": "synthetic",
                       "configuration": f"scripts/build-iso.sh in two separate job directories; host tools: {hosts}; "
                                        "nothing was started"},
            "procedure": {"id": "scripts/image-contents.py compare", "revision": hashlib.sha256(
                b"".join((ROOT / name).read_bytes() for name in PROCEDURE)).hexdigest()},
            "observation": observation}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("describe")
    for name in ("--iso", "--frozen", "--ledger", "--packed", "--unpacked", "--output"):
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
    command.add_argument("--receipt", type=Path)
    command.set_defaults(run=compare)
    args = parser.parse_args()
    try:
        return args.run(args)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
