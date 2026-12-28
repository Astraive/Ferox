#!/usr/bin/env python3
"""Look into a finished ISO. See docs/architecture/clean-builds.md.

    image-contents.py describe --iso ISO --frozen FILE --ledger FILE --packed SFS --unpacked ROOT --epoch N --output contents.json.gz
        check the medium against image/media-layout.json and its root, SFS unpacked, against the frozen inventory that it
        was made from, and add the ledger of where everything in it comes from (needs root)
    image-contents.py verify DIR [--lock LOCK]
        check the files of a build result against its receipt, and the receipt against the input lock
    image-contents.py review DIR [--lock LOCK]
        the same, and the receipt against the recipe of this checkout, image/targets.json and every boot file and root in the ISO
    image-contents.py compare DIR DIR [--output REPORT] [--receipt FILE] [--criterion ID --situation TEXT] [--clock-ahead SECONDS]
        compare two results; exit status 0 only when both were built independently and have the same bytes
    image-contents.py dossier REPORT [REPORT] --correction TEXT
        put a comparison that found a difference beside the one after the correction; exit status 0 only when two builds
        that finished after the first ones have the same bytes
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

from ferox_image import candidate, contents, inventory, targets, workspace  # noqa: E402
from ferox_image.documents import Refusal, canonical_bytes, parse_json  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

SHOWN = 40
PROCEDURE = ("scripts/image-contents.py", "image/ferox_image/contents.py", "image/ferox_image/inventory.py")


def describe(args) -> int:
    layout = contents.read_layout((ROOT / "image/media-layout.json").read_bytes())
    frozen = json.loads(gzip.decompress(args.frozen.read_bytes()))
    result = contents.describe(args.iso, layout, frozen, inventory.take(args.unpacked), args.epoch)
    contents.check_unpacked(result, args.packed)
    result["ledger"] = json.loads(args.ledger.read_bytes())
    texts = [(name, contents.read_extent(args.iso, place)) for name, place in result["media"]["files"].items()
             if place["role"] != "root" and name not in result["bundles"]]
    texts += contents.written_here(result["ledger"]["paths"], args.unpacked)
    # The unpacked root is WORK/job-.../build/unpacked.
    if problems := contents.leaked_paths(texts, {"work directory": f"{args.unpacked.resolve().parents[2]}/", "checkout": f"{ROOT}/"}):
        raise Refusal(problems)
    # That of the build root is the same on every computer, so it is told and does no harm.
    fixed = [item.path for item in contents.leaked_paths(texts, {"build root": "/srv/ferox/"})]
    contents.write(result, args.output)
    media = result["media"]
    print(f"{len(texts)} files that this build wrote hold no path of this computer; the fixed one of the build root is in "
          f"{', '.join(fixed) or 'none'}")
    print(f"one packed root with {len(result['root']['paths'])} paths, {len(result['loader'])} boot files, "
          f"medium {media['identity']}")
    return 0


def verify(args) -> int:
    receipt = candidate.verify(args.directory, decode(args.lock.read_bytes()) if args.lock else None)
    print(f"{receipt['image']['filename']} is the image of its receipt: sha256 {receipt['image']['sha256']}")
    print(f"inputs: {receipt['inputs']['lock']['identity']}, source {receipt['source']['revision']}, "
          f"{receipt['architecture']} for {', '.join(receipt['firmware'])}; {receipt['status']}")
    return 0


def review(args) -> int:
    verify(args)
    lock, (receipt, described) = decode(args.lock.read_bytes()), candidate.evidence(args.directory)
    lineage = candidate.lineage(receipt, lock, workspace.components(ROOT, lock))
    coverage = candidate.coverage(targets.decode((ROOT / "image/targets.json").read_bytes()), receipt)
    parts = candidate.components(args.directory / receipt["image"]["filename"], receipt, described)
    print(f"lineage: job {lineage['job']}, recipe {lineage['recipe']}")
    for name, row in coverage["rows"].items():
        print(f"row {name}: {row['decision']}, {row['status']}")
    for name, digest in parts["parts"].items():
        print(f"part {name}: {digest}")
    for name, row in receipt["stages"].items():
        print(f"stage {name}: {', '.join(row['buildRoot'].values()) or 'only programs of this computer'}")
    return 0


def compare(args) -> int:
    sides = [candidate.evidence(directory) for directory in args.directories]
    report = contents.compare(sides[0][1], sides[1][1], (sides[0][0], sides[1][0]), args.clock_ahead)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for build in report["builds"]:
        print(f"build {build['id']}: root {build['root']}, image {build['image']}")
    print(f"pair: {report['pair']['status']}; not judged: {json.dumps(report['pair']['variance'])[:2000]}")
    for name, rows in report["layers"].items():
        print(f"{name}: {len(rows)} differences")
        for row in rows[:SHOWN]:
            print(f"  {json.dumps(row)}")
    print(f"the packed roots are {'equal' if report['root']['equal'] else 'not equal'}: {json.dumps(report['root'])}")
    for name, row in report["components"].items():
        print(f"{row['part']} {name}: {'equal' if row['equal'] else 'not equal'}; {json.dumps(row.get('members', [])[:SHOWN])}")
    for row in report["regions"][:SHOWN]:
        print(f"region {json.dumps(row)}")
    print(f"{report['status']}; first layer that differs: {report['firstLayer']}; gate: {report['gate']}; verdict: {report['verdict']}")
    if args.receipt:
        receipt = as_receipt(report, (sides[0][0], sides[1][0]), args.criterion, args.situation)
        args.receipt.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print("RECEIPT " + json.dumps(receipt))
    return 0 if report["status"] == "reproduced" else 1


def dossier(args) -> int:
    before, *after = (parse_json(path.read_bytes()) for path in args.reports)
    result = contents.dossier(before, args.correction, after[0] if after else None)
    print(json.dumps(result, indent=2))
    return 0 if result["outcome"] == "reproduced" else 1


def as_receipt(report: dict, receipts: tuple[dict, dict], criterion: str, situation: str) -> dict:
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
    return {
        "schemaVersion": "1.0", "criterionId": criterion, "source": {"revision": built["source"]["revision"]},
        "subject": {"kind": "image", "identity": built["image"]["filename"], "sha256": built["image"]["sha256"]}, "target": {
            "id": "hosted-linux-builders", "modality": "synthetic",
            "configuration": f"scripts/build-iso.sh in {situation}; host tools: {hosts}; nothing was started"
        }, "procedure": {
            "id": "scripts/image-contents.py compare", "revision": hashlib.sha256(b"".join(
                (ROOT / name).read_bytes() for name in PROCEDURE)).hexdigest()
        }, "observation": observation
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("describe")
    for name in ("--iso", "--frozen", "--ledger", "--packed", "--unpacked", "--output"):
        command.add_argument(name, type=Path, required=True)
    command.add_argument("--epoch", type=int, required=True)
    command.set_defaults(run=describe)
    for name, action in (("verify", verify), ("review", review)):
        command = commands.add_parser(name)
        command.add_argument("directory", type=Path)
        command.add_argument("--lock", type=Path, default=ROOT / "image/inputs.lock.json")
        command.set_defaults(run=action)
    command = commands.add_parser("compare")
    command.add_argument("directories", type=Path, nargs=2)
    command.add_argument("--output", type=Path)
    command.add_argument("--receipt", type=Path)
    command.add_argument("--criterion", default="IMG-006/two-clean-builds")
    command.add_argument("--situation", default="two separate job directories")
    command.add_argument("--clock-ahead", type=int, default=0, metavar="SECONDS",
                         help="how far the clock of the second build was set forward for a test; the report has its real time")
    command.set_defaults(run=compare)
    command = commands.add_parser("dossier")
    command.add_argument("reports", type=Path, nargs="+")
    command.add_argument("--correction", required=True)
    command.set_defaults(run=dossier)
    args = parser.parse_args()
    try:
        return args.run(args)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
