#!/usr/bin/env python3
"""Plan the medium, check it before it is written, and read the finished one back. See docs/architecture/image-medium.md.

    image-medium.py identify --job JOB --epoch N --profile DIR
        make the identities of the medium and of the image from the job's record, put them into the boot entries of the copied
        profile, and print them
    image-medium.py plan TREE --partition DIR --image IMG --blocks N --job JOB
        name the owner and the consumer of every file, compare the names in every reader, and lay out the regions
    image-medium.py ready TREE --partition DIR --job JOB
        directly before writing: the files are still those of the plan
    image-medium.py finished ISO TREE --image IMG --job JOB
        compare the written medium with the plan, and write JOB/authoring.json
    image-medium.py partitions IMG IMG
        compare two EFI partitions byte by byte, and name the first field that differs; exit status 0 only for the same bytes

TREE holds the files of the medium, DIR the unpacked files of its EFI partition, IMG that partition. The identity and the
plan are kept in JOB as identity.json and medium.json.
"""
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "image"
sys.path.insert(0, str(IMAGE))

from ferox_image import boot_path, contents, iso_layout, medium, targets, workspace  # noqa: E402
from ferox_image.acquire import file_digest  # noqa: E402
from ferox_image.documents import Refusal, parse_json, refuse  # noqa: E402

PLACEHOLDERS = {"%ARCHISO_UUID%": "identity", "%FEROX_IMAGE%": "image"}  # the first is archiso's own word
ENTRIES = ("syslinux/*.cfg", "efiboot/loader/entries/*.conf")


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def read(job: Path, name: str) -> dict:
    return parse_json((job / name).read_bytes())


def identify(args) -> None:
    made = medium.derive(workspace.load(args.job).components, args.epoch) | {"epoch": args.epoch}
    places = [path for pattern in ENTRIES for path in sorted(args.profile.glob(pattern))]
    for path in places:
        text = path.read_text(encoding="utf-8")
        for word, name in PLACEHOLDERS.items():
            if word not in text:
                raise refuse("no-search", f"/{path.name}", "the entry does not say which medium and image it belongs to",
                             subject=path.name, related=(word,))
            text = text.replace(word, made[name])
        path.write_text(text, encoding="utf-8")
    write(args.job / "identity.json", made)
    print(made["identity"], made["image"])


def plan(args) -> None:
    layout = contents.read_layout((IMAGE / "media-layout.json").read_bytes())
    made = read(args.job, "identity.json")
    files, partition = medium.tree(args.tree), medium.tree(args.partition)
    assets = medium.asset_map(layout, files, partition)
    # xorriso adds the boot catalog, one sector long.
    written = {name: path.stat().st_size for name, path in files.items()} | {
        name: iso_layout.SECTOR for name, row in layout["boot"].items() if row["owner"] == "xorriso"}
    names = medium.check_names(written, ("iso9660", "joliet", "rockRidge"))
    names |= medium.check_names(partition, ("fat",))
    held = medium.partition_inventory(args.image, partition, made["epoch"])
    regions = medium.plan_extents(written, args.image.stat().st_size, args.blocks)
    write(args.job / "medium.json", {"assets": assets, "names": names, "regions": regions, "partition": held,
                                     "index": medium.index(layout, files, partition, made["identity"])})
    print(f"{len(assets)} files with an owner and a consumer, each with one name for every reader; "
          f"{regions[-1]['end']} bytes, the EFI partition at {regions[-2]['start']}")
    print(f"the EFI partition holds {len(held['files'])} files, and was made with {json.dumps(held['generated'])}")


def ready(args) -> None:
    index = read(args.job, "medium.json")["index"]
    medium.check_index(index, medium.tree(args.tree), medium.tree(args.partition))
    print(f"{len(index['files'])} files are those of the index")


def finished(args) -> None:
    planned, identity = read(args.job, "medium.json"), read(args.job, "identity.json")
    policy = targets.decode((IMAGE / "targets.json").read_bytes())
    firmware = tuple(targets.select(policy, request).firmware for request in targets.profile_requests(IMAGE / "profile"))
    entries = iso_layout.representation(iso_layout.inspect(args.iso), firmware)
    regions = medium.extents(args.iso)
    medium.compare_extents(planned["regions"], regions)
    readers = medium.compare_names(planned["names"], args.iso)
    files = medium.compare_index(planned["index"], args.iso, medium.tree(args.tree), args.image)
    descriptor = contents.volume(args.iso)
    if (found := contents.identity_of(descriptor)) != identity["identity"]:
        raise refuse("other-identity", "/volume/modified", f"the medium says {found}, not {identity['identity']}",
                     subject="identity")
    write(args.job / "authoring.json", {
        "kind": "ferox-medium-authoring", "schemaVersion": 1, "identity": identity, "transports": entries, "readers": readers,
        "regions": regions, "payload": files, "assets": planned["assets"], "partition": planned["partition"], "volume": descriptor,
        "iso": {"digest": file_digest(args.iso), "bytes": args.iso.stat().st_size,
                "note": "The digest is outside of the medium, which only knows its identity."}})
    print(f"the medium {found} has {len(files)} files of the index in {len(regions)} regions without a conflict, the same for "
          f"{len(readers)} readers, and an entry for {' and '.join(firmware)}")


def partitions(args) -> None:
    report = boot_path.compare_partitions(*args.images)
    print(json.dumps(report, indent=2))
    if first := report["first"]:
        raise refuse("other-partition", "/partition", f"differs first at byte {first['offset']}: {first['field']} is "
                     f"{' and '.join(first['values'])}", subject=first["field"], related=tuple(report["digests"]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("identify")
    command.add_argument("--epoch", type=int, required=True)
    command.add_argument("--profile", type=Path, required=True)
    command.set_defaults(run=identify)
    command = commands.add_parser("plan")
    command.add_argument("tree", type=Path)
    command.add_argument("--partition", type=Path, required=True)
    command.add_argument("--image", type=Path, required=True)
    command.add_argument("--blocks", type=int, required=True)
    command.set_defaults(run=plan)
    command = commands.add_parser("ready")
    command.add_argument("tree", type=Path)
    command.add_argument("--partition", type=Path, required=True)
    command.set_defaults(run=ready)
    command = commands.add_parser("finished")
    command.add_argument("iso", type=Path)
    command.add_argument("tree", type=Path)
    command.add_argument("--image", type=Path, required=True)
    command.set_defaults(run=finished)
    command = commands.add_parser("partitions")
    command.add_argument("images", type=Path, nargs=2)
    command.set_defaults(run=partitions)
    for name, command in commands.choices.items():
        if name == "partitions":
            continue
        command.add_argument("--job", type=Path, required=True)
    args = parser.parse_args()
    try:
        args.run(args)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
