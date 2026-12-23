#!/usr/bin/env python3
"""The bookkeeping of scripts/build-iso.sh: its environment, directories, boundaries and result.

    build-job.py environment host|stage               the whole environment, as NAME=VALUE with a null byte after each
    build-job.py preflight --work DIR --output DIR [--resume]
                                                      refuse paths, file systems and disks that will not do
    build-job.py open --work DIR --output DIR [--resume]
                                                      print the job directory, then its whole stages
    build-job.py complete JOB STAGE                   record that a stage is whole
    build-job.py place SOURCE DESTINATION             copy a tree of this repository with fixed owner, modes and times
    build-job.py staged OUTPUT                        make the private directory in which a result is collected
    build-job.py promote PART OUTPUT                  give a whole result its name
"""
from collections.abc import Iterable
from pathlib import Path
import argparse
import os
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import environment, staging, workspace  # noqa: E402
from ferox_image.documents import Refusal, parse_json, refuse  # noqa: E402
from ferox_image.live_session import decode as read_session  # noqa: E402
from ferox_image.lock import Lock, decode as read_lock  # noqa: E402

RESULT = ("ferox-0.1.0-alpha.1-x86_64.iso", "packages.lock.json", "licenses.txt", "contents.json.gz", "build-receipt.json")


def tell(line: str) -> None:
    print(line, file=sys.stderr)


def epoch() -> str:
    return environment.source_date_epoch(parse_json((ROOT / "image/inputs.json").read_bytes()))


def show_environment(args) -> None:
    scope = environment.decode((ROOT / "image/build-environment.json").read_bytes())[args.scope]
    given = {"SOURCE_DATE_EPOCH": epoch()} if args.scope == "stage" else {}
    values = environment.effective(scope, os.environ, given)
    sys.stdout.write("".join(f"{name}={value}\0" for name, value in values.items()))


def preflight(args) -> None:
    lock = read_lock((ROOT / "image/inputs.lock.json").read_bytes())
    if time.time() < int(epoch()):
        raise refuse("clock-behind", "/", "this computer's clock is earlier than the snapshot; files made now would keep "
                     "their own times", subject="clock")
    areas = workspace.lay_out(ROOT, args.work, args.output)
    for name, path in areas.items():
        print(f"{name}: {path}")
    if not args.resume:  # a stopped job already holds some of it, so open_job looks again once it knows what
        check_space(lock, areas["work"], areas["output"])
    areas["work"].mkdir(parents=True, exist_ok=True)
    print("file system: " + ", ".join(workspace.probe(areas["work"])) + " are kept")


def check_space(lock: Lock, work: Path, output: Path, completed: Iterable[str] = ()) -> None:
    sheet = workspace.worksheet(lock, work / "cache", completed)
    for use, rows in sheet.items():
        tell(f"{use}: {sum(rows.values()) // workspace.MIB} MiB (" + ", ".join(
            f"{name} {size // workspace.MIB}" for name, size in rows.items()) + ")")
    workspace.check_capacity(sheet, work, output)


def open_job(args) -> None:
    lock = read_lock((ROOT / "image/inputs.lock.json").read_bytes())
    job = workspace.open_job(args.work.resolve(), workspace.components(ROOT, lock), args.resume, tell)
    if args.resume:
        check_space(lock, args.work.resolve(), args.output.resolve(), job.completed)
    print(job.directory)
    print(*job.completed)


def complete(args) -> None:
    job = workspace.load(args.job).complete(args.stage)
    print(f"{args.stage} is whole: {job.completed[args.stage]}")


def place(args) -> None:
    session = read_session((ROOT / "image/live-session.json").read_bytes())
    owners = staging.Owners.of(session.identities)
    staging.place(args.source, args.destination, owners.numbers("root:root"), int(epoch()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("environment")
    command.add_argument("scope", choices=environment.SCOPES)
    command.set_defaults(run=show_environment)
    command = commands.add_parser("preflight")
    command.add_argument("--work", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--resume", action="store_true")
    command.set_defaults(run=preflight)
    command = commands.add_parser("open")
    command.add_argument("--work", type=Path, required=True)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--resume", action="store_true")
    command.set_defaults(run=open_job)
    command = commands.add_parser("complete")
    command.add_argument("job", type=Path)
    command.add_argument("stage", choices=workspace.STAGES)
    command.set_defaults(run=complete)
    command = commands.add_parser("place")
    command.add_argument("source", type=Path)
    command.add_argument("destination", type=Path)
    command.set_defaults(run=place)
    command = commands.add_parser("staged")
    command.add_argument("output", type=Path)
    command.set_defaults(run=lambda args: print(workspace.staged(args.output.resolve())))
    command = commands.add_parser("promote")
    command.add_argument("part", type=Path)
    command.add_argument("output", type=Path)
    command.set_defaults(run=lambda args: workspace.promote(args.part, args.output.resolve(), RESULT))
    args = parser.parse_args()
    try:
        args.run(args)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
