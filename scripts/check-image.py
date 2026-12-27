#!/usr/bin/env python3
"""Check an image's target and tools. See docs/architecture/image-targets.md and image-toolchain.md.

  plan                      the dry plan: approved rows and their loader inputs; nothing is downloaded
  fixtures                  the virtual machine firmware for the included rows on this computer
  root --root R             is this package root the pinned base?
  packages --cache DIR      look for programs of another processor in the locked packages, and at the boot loaders
  tools --root R            compare the build root's tools with image/toolchain.json
  archivers                 round trip of file properties with the build's archivers; needs root
  linkage --root R FILE...  libraries of target programs, from the target's root only
  helpers -- COMMAND...     run a command and list every program and library it used; needs strace
  iso FILE                  how each planned firmware can start this ISO, and which files it would then use

Every command prints JSON, or one line per reason and exit status 1. Only helpers starts something else than the
known tools, and only `tools --write` changes a file.
"""
from dataclasses import replace
from pathlib import Path
import argparse
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import archivers, assets, boot_path, iso_layout, linkage, lock, roots, targets, toolchain  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402

PROFILE = ROOT / "image/profile"
ROUTES = ROOT / "image/boot-routes.json"
MANIFEST = ROOT / "image/toolchain.json"


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--architecture", help="default: what the profile says")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan").add_argument("--firmware", action="append", help="default: the profile's boot modes")
    commands.add_parser("fixtures").add_argument("--root", type=Path, default=Path("/"))
    root = commands.add_parser("root")
    root.add_argument("--root", type=Path, required=True)
    root.add_argument("--target", choices=lock.TARGETS, default="build")
    packages = commands.add_parser("packages")
    packages.add_argument("--cache", type=Path, required=True)
    packages.add_argument("--target", choices=lock.TARGETS, default="image")
    tools = commands.add_parser("tools")
    tools.add_argument("--root", type=Path, required=True)
    tools.add_argument("--use", choices=toolchain.USES, action="append", help="default: all")
    tools.add_argument("--write", action="store_true", help="pin what the root has, for review")
    modes = commands.add_parser("archivers")
    modes.add_argument("--mode", choices=archivers.BUILD_MODES, action="append", help="default: all")
    linked = commands.add_parser("linkage")
    linked.add_argument("--root", type=Path, required=True)
    linked.add_argument("files", type=Path, nargs="+")
    commands.add_parser("helpers").add_argument("run", nargs="+", metavar="COMMAND")
    commands.add_parser("iso").add_argument("file", type=Path)
    return parser.parse_args()


def requests(args) -> tuple[targets.Request, ...]:
    """The profile's own requests, unless the command line names others."""
    wanted = targets.profile_requests(PROFILE)
    architecture, packages = args.architecture or wanted[0].architecture, wanted[0].packages
    if firmware := getattr(args, "firmware", None):
        return tuple(targets.Request(architecture, packages, name) for name in firmware)
    return tuple(targets.Request(architecture, item.packages, item.firmware, item.loader) for item in wanted)


def each(items, check) -> list:
    """Check every item, so that one refusal does not hide the next."""
    results, problems = [], []
    for item in items:
        try:
            results.append(check(item))
        except Refusal as refusal:
            problems += refusal.diagnostics
    if problems:
        raise Refusal(problems)
    return results


def included(policy, args) -> list[targets.Row]:
    return [targets.select(policy, request) for request in requests(args)]


def check_packages(policy, locked, args) -> dict:
    results = each((package for package in locked.packages if package.target == args.target),
                   lambda package: assets.classify(policy, package, args.cache / package.filename))
    loaders = []
    if args.target == "image":
        present = {package.name: args.cache / package.filename for package in locked.packages if package.target == "image"}
        loaders = each(included(policy, args), lambda row: boot_path.packaged_asset(row, present[row.packages[0]]))
    return {"packages": len(results), "bootLoaders": loaders, "portableData": [item["package"] for item in results
                                                       if item["rule"] == "portable-data"],
            "programs": sum(item["programs"] for item in results),
            "foreignCode": {item["package"]: item["foreignCode"] for item in results if item["foreignCode"]}}


def check_tools(policy, locked, args) -> dict:
    approved = toolchain.decode(MANIFEST.read_bytes())
    if args.use:
        chosen = tuple(tool for tool in approved.tools if tool.use in args.use)
        approved = replace(approved, tools=chosen)
    architecture = policy.architecture(requests(args)[0].architecture).resolved
    host = toolchain.host_tools(approved.host)
    measured = toolchain.measure(approved, args.root, policy.base.inventory)
    if args.write:
        if args.use:
            raise SystemExit("ERROR: --write needs all tools")
        approved = replace(measured, snapshot=locked.snapshot.identity, architecture=architecture)
        MANIFEST.write_bytes(toolchain.serialize(approved))
    toolchain.compare(approved, measured, architecture, locked.snapshot.identity)
    return {"target": architecture, "snapshot": approved.snapshot, "host": host,
            "buildRoot": {tool.name: f"{tool.package} {tool.version}" for tool in measured.tools}}


def run(args) -> object:
    policy = targets.decode((ROOT / "image/targets.json").read_bytes())
    locked = lock.decode((ROOT / "image/inputs.lock.json").read_bytes())
    if args.command == "plan":
        return targets.plan(policy, requests(args), locked, PROFILE)
    if args.command == "fixtures":
        return each(included(policy, args), lambda row: targets.firmware_fixture(row, args.root))
    if args.command == "root":
        return roots.bind(policy, locked, args.target, args.root)
    if args.command == "packages":
        return check_packages(policy, locked, args)
    if args.command == "tools":
        return check_tools(policy, locked, args)
    if args.command == "archivers":
        return archivers.probe({name: archivers.BUILD_MODES[name] for name in args.mode or archivers.BUILD_MODES})
    if args.command == "linkage":
        return {str(path): linkage.check(path, args.root) for path in args.files}
    if args.command == "helpers":
        files = toolchain.origins(toolchain.trace(args.run, stdout=sys.stderr), policy.base.inventory)
        return {"fingerprint": toolchain.fingerprint(files), "files": files}
    rows = included(policy, args)
    entries = iso_layout.representation(iso_layout.inspect(args.file), tuple(row.firmware for row in rows))
    report = boot_path.review(boot_path.Medium.open(args.file), rows, boot_path.read_policy(ROUTES.read_bytes()))
    boot_path.check_transports(report)
    # The whole report goes to a file; these are the lines for the log of a build.
    print(f"one root, {json.dumps(report['payload']['roots'])}", file=sys.stderr)
    for name, ways in report["transports"].items():
        print(f"{name}: {report['routes'][name]['loader']['digest']}; {json.dumps(ways)}", file=sys.stderr)
    return {"entries": entries, "paths": report}


def main() -> int:
    args = arguments()
    try:
        print(json.dumps(run(args), indent=2))
    except (Refusal, OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        prefix = "" if isinstance(error, Refusal) else f"{type(error).__name__}: "
        print("\n".join(f"ERROR: {prefix}{line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
