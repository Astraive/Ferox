#!/usr/bin/env python3
"""Plan, review, try and freeze the root of the image. See docs/architecture/image-root.md.

    image-root.py plan --packages DIR --output PLAN
        put the locked packages in order, and compare the files that they declare, before any is unpacked
    image-root.py review ROOT --plan PLAN --log LOG --epoch N --ledger FILE --frozen FILE
        account for every path of the staged root, finish it, and freeze its inventory. ROOT gets new times, nothing else
    image-root.py start ROOT [--without PATH]
        log the live user in to the root and start its commands, under a layer in memory
    image-root.py packed ROOT --frozen FILE --packed SFS --unpacked DIR --options FILE --arguments FILE --output LOG
        check that the packed root is the frozen one, and that every setting of the writer is reviewed. The options are the
        writer's own list, and the arguments are those with which mkarchiso called it

ROOT is build/work/x86_64/airootfs of a build. All but plan need root.
"""
from collections import Counter
from pathlib import Path
import argparse
import gzip
import json
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "image"
sys.path.insert(0, str(IMAGE))

from ferox_image import (contents, first_start, inventory, kernel, live_session, live_terminal, lock as input_lock,  # noqa: E402
                         native_root, packing, root_files, root_ledger)
from ferox_image.documents import Refusal, parse_json  # noqa: E402

LISTS = {"sharedDirectories": native_root.shared_directories, "sharedFiles": native_root.shared_files}


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")


def locked() -> input_lock.Lock:
    return input_lock.decode((IMAGE / "inputs.lock.json").read_bytes())


def plan(args) -> None:
    lock = locked()
    packages = {package.name: package for package in lock.packages if package.target == "image"}
    result = native_root.plan(packages.values(), lock.requested["image"])
    if result["excluded"]:
        raise Refusal(root_ledger.Diagnostic("unneeded-package", "/packages", row["reason"], subject=row["package"],
                                             related=tuple(row["requiredBy"])) for row in result["excluded"])
    records = {name: native_root.record(args.packages / package.filename) for name, package in packages.items()}
    contributed, reviewed, found = native_root.contributions(records), root_files.decode(
        (IMAGE / "root-files.json").read_bytes()), []
    for part, check in LISTS.items():
        try:
            result[part] = check(contributed, reviewed[part])
        except Refusal as refusal:
            found += refusal.diagnostics
    root_ledger.refuse_all(found)
    write(args.output, result | {"records": native_root.record_digests(records)})
    print(
        f"{len(result['steps'])} packages in order, {len(contributed)} paths; {len(result['sharedDirectories'])} directories and "
        f"{len(result['sharedFiles'])} files of more than one package, all agreed")


def review(args) -> None:
    lock, planned = locked(), parse_json(args.plan.read_bytes())
    needs = {package.name: package.requires for package in lock.packages if package.target == "image"}
    found = native_root.check_order(planned["steps"], needs,
                                    native_root.installed_order(args.log.read_text(encoding="utf-8", errors="replace")))
    native = root_files.records(args.root)
    records = native_root.record_digests(native)
    found += [
        root_ledger.Diagnostic("other-record", f"/{root_files.LOCAL}", "is not the list of files that the admitted package has",
                               subject=name) for name in sorted(records.keys() | planned["records"].keys())
        if records.get(name) != planned["records"].get(name)
    ]
    rows = inventory.take(args.root)
    ledger, wrong = root_files.review(IMAGE, args.root, rows)
    policy, terminal = (module.decode((IMAGE / name).read_bytes()) for module, name in (
        (live_session, "live-session.json"), (live_terminal, "live-terminal.json")))
    commands = (root_files.command(rows, terminal.search_path, name) for name in terminal.commands)
    owners, unowned = native_root.lookups(native_root.contributions(native), lock, (
        f"/{path}" for path in commands if ledger["paths"].get(path, {}).get("by") == "packages"))
    ledger["lookups"] = owners
    # Nothing is touched when anything is wrong, so a changed file keeps the time that shows it.
    late = len(inventory.late(rows, args.epoch))
    frozen = inventory.finish(args.root, args.epoch, rows, [*found, *wrong, *unowned])
    tables = {"system": live_session.service_states(policy.system, live_session.units_of(policy, args.root)),
              "user": live_session.service_states(policy.user, live_session.user_units_of(policy, args.root))}
    ledger["baseline"] = root_files.baseline(planned["steps"], ledger["paths"], rows, terminal.commands, terminal.search_path,
                                             tables)
    write(args.ledger, ledger)
    print("\n".join(f"{path} is of {owner}" for path, owner in owners.items()))
    boot, inputs = ledger["roles"]["boot"], Counter(row["role"] for row in ledger["roles"]["inputs"].values())
    print(f"the start needs {len(boot['packages'])} packages, {boot['identity']}, and none of the "
          f"{len(ledger['roles']['optional'])} optional ones; inputs: " + ", ".join(f"{count} {role}" for role, count in sorted(inputs.items())))
    args.frozen.write_bytes(gzip.compress(inventory.encode(frozen), 1, mtime=0))
    print(
        f"{len(frozen)} paths, each with an owner and a reason; {len(ledger['links'])} links, {len(ledger['programs']['needs'])} programs and "
        f"libraries, {len(ledger['owners'])} owners; {late} times set; frozen as {inventory.identity(frozen)}")


def start(args) -> int:
    policy, terminal = (module.decode((IMAGE / name).read_bytes()) for module, name in (
        (live_session, "live-session.json"), (live_terminal, "live-terminal.json")))
    user = policy.live_user.name
    transcript = first_start.run(args.root, user, terminal.commands, args.without)
    try:
        result = first_start.judge(transcript, user, terminal.commands)
    except Refusal:
        print(transcript, file=sys.stderr)
        raise
    print(
        f"{result['user']} reaches {result['shell']} in the staged root, and all {len(result['commands'])} commands start there")
    return 0


def frozen_rows(path: Path) -> inventory.Inventory:
    return json.loads(gzip.decompress(path.read_bytes()))  # names that are no UTF-8 are escaped in a way that parse_json refuses


def packed(args) -> None:
    policy = packing.decode((IMAGE / "packed-root.json").read_bytes())
    packing.decide(policy, kernel.read_options((IMAGE / "kernel/config.x86_64").read_bytes()))
    header = contents.packed_root(args.packed, {"start": 0, "bytes": args.packed.stat().st_size})
    version = next(package.version for package in locked().packages
                   if (package.target, package.name) == ("build", policy["writer"]["package"]))
    settings = packing.fingerprint(policy, version, args.options.read_text(encoding="utf-8", errors="replace"),
                                   packing.call(args.arguments.read_text(encoding="utf-8")), header)
    layout = contents.read_layout((IMAGE / "media-layout.json").read_bytes())
    log = packing.generation(frozen_rows(args.frozen), inventory.take(args.root), inventory.take(args.unpacked), header, settings,
                             layout["root"]["notKept"])
    write(args.output, log)
    print(f"the packed root {log['packed']} is the frozen one: {log['objects']} objects, settings {settings['fingerprint']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("plan")
    command.add_argument("--packages", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command.set_defaults(run=plan)
    command = commands.add_parser("review")
    command.add_argument("root", type=Path)
    for name in ("--plan", "--log", "--ledger", "--frozen"):
        command.add_argument(name, type=Path, required=True)
    command.add_argument("--epoch", type=int, required=True)
    command.set_defaults(run=review)
    command = commands.add_parser("start")
    command.add_argument("root", type=Path)
    command.add_argument("--without", default="", metavar="PATH")
    command.set_defaults(run=start)
    command = commands.add_parser("packed")
    command.add_argument("root", type=Path)
    for name in ("--frozen", "--packed", "--unpacked", "--options", "--arguments", "--output"):
        command.add_argument(name, type=Path, required=True)
    command.set_defaults(run=packed)
    args = parser.parse_args()
    try:
        args.run(args)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
