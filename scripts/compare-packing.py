#!/usr/bin/env python3
"""Pack one root in several ways, and say what each costs. It decides nothing: image/packed-root.json does.

    compare-packing.py ROOT --class TEXT [--processors 1 4] [--scratch DIR] [--output REPORT]

ROOT is packed with every eligible SquashFS setting of image/packed-root.json, once for each number of processors. The report
has the size of the root and of each payload, the time to read everything back, and whether the number of processors changed
a byte. TEXT says on what kind of computer that was: times of two kinds are never compared. Needs root, to keep the owners.
"""
from pathlib import Path
import argparse
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import contents, inventory, kernel, packing  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402

COMPRESSION = {"-comp", "-Xcompression-level"}  # what a format decides; everything else is the review's
PARALLEL = {"-processors"}


def eligible(policy: dict) -> dict[str, dict[str, str]]:
    """The settings to try: the given ones of the review, with the compression of each format that a start could read."""
    table = packing.decide(policy, kernel.read_options((ROOT / "image/kernel/config.x86_64").read_bytes()))["table"]
    given = {name: row["value"] for name, row in policy["writer"]["options"].items() if row["from"] != "default"}
    result = {}
    for name, row in policy["candidates"].items():
        if row["fileSystem"] == "squashfs" and table[name]["eligible"]:
            result[name] = given | {"-comp": row["compression"]}
            if row["compression"] != given["-comp"]:
                del result[name]["-Xcompression-level"]  # a level of zstd means nothing to another program
    return result


def run(tree: Path, scratch: Path, name: str, settings: dict[str, str], processors: int, kind: str,
        rows: inventory.Inventory) -> dict:
    settings = settings | {"-processors": str(processors)}
    packed, unpacked = scratch / "packed", scratch / "unpacked"
    words = [word for option, value in settings.items() for word in ([option] if value == "set" else [option, value])]
    newest = max(row["time"] for row in rows.values())  # with an earlier one, mksquashfs would cut the later times
    environment = {"PATH": "/usr/bin:/bin:/usr/sbin", "SOURCE_DATE_EPOCH": str(newest)}
    subprocess.run(["mksquashfs", tree, packed, "-quiet", "-no-progress", *words], check=True, env=environment,
                   stdout=subprocess.DEVNULL)
    before, begin = resource.getrusage(resource.RUSAGE_CHILDREN), time.monotonic()
    subprocess.run(["unsquashfs", "-quiet", "-no-progress", "-processors", "1", "-dest", unpacked, packed], check=True,
                   env=environment, stdout=subprocess.DEVNULL)
    seconds, after = time.monotonic() - begin, resource.getrusage(resource.RUSAGE_CHILDREN)
    other = inventory.differences(rows, inventory.take(unpacked))
    header = contents.packed_root(packed, {"start": 0, "bytes": packed.stat().st_size})
    shutil.rmtree(unpacked)
    packed.unlink()
    return {"id": f"{name}, {processors} processors", "format": name, "input": inventory.identity(rows), "class": kind, "settings": settings,
            "payload": {"bytes": header["bytes"], "digest": header["digest"]}, "readBack": {
                "sameRoot": not other, **({"differences": other[:5]} if other else {}), "seconds": round(seconds, 3),
                "processorSeconds": round(after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime, 3)}}


def measure(tree: Path, kind: str, processors: list[int], scratch: Path) -> dict:
    policy = packing.decode((ROOT / "image/packed-root.json").read_bytes())
    rows = inventory.take(tree)
    root, runs = inventory.identity(rows), []
    for name, settings in eligible(policy).items():
        runs += [run(tree, scratch, name, settings, number, kind, rows) for number in processors]
    formats = [[one for one in runs if one["format"] == name] for name in dict.fromkeys(one["format"] for one in runs)]
    for group in formats:
        packing.comparable(group, PARALLEL)
    packing.comparable([group[0] for group in formats], COMPRESSION)
    return {"kind": "ferox-packing-comparison", "schemaVersion": 1, "class": kind, "writer": {
                "package": policy["writer"]["package"],
                "version": subprocess.run(["mksquashfs", "-version"], capture_output=True, text=True).stdout.splitlines()[0]},
            "root": {"identity": root, "paths": len(rows), "files": sum(row["type"] == "file" for row in rows.values()),
                     "bytes": sum((tree / path).lstat().st_size for path, row in rows.items() if row["type"] == "file"
                                  and "sameFileAs" not in row)},
            "runs": runs, "processors": {group[0]["format"]: {
                "tried": [one["settings"]["-processors"] for one in group],
                "sameBytes": len({one["payload"]["digest"] for one in group}) == 1} for group in formats},
            "selected": policy["selected"], "note": "Observed on this computer with this root. No promise about another one."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("--class", dest="kind", required=True)
    parser.add_argument("--processors", type=int, nargs="+", default=[1, 4])
    parser.add_argument("--scratch", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if os.geteuid():
        parser.error("needs root, to keep the owners of the files")
    try:
        with tempfile.TemporaryDirectory(prefix="ferox-packing-", dir=args.scratch) as directory:
            report = measure(args.root, args.kind, args.processors, Path(directory))
    except (Refusal, OSError, subprocess.CalledProcessError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    text = json.dumps(report, indent=2) + "\n"
    args.output.write_text(text, encoding="utf-8") if args.output else print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
