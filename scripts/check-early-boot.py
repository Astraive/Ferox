#!/usr/bin/env python3
"""Check what starts before the live root is mounted. See docs/architecture/early-boot.md.

  plan --packages DIR            before the image is assembled: the kernel package, its configuration and the profile
  image --root ROOT --initramfs FILE --payload FILE
                                 the finished initramfs and packed root, against the root they were made from
  transition BEFORE AFTER        what a new kernel package changes in the early modules and their firmware
  compare FIRST SECOND           every entry in which two initramfs files differ

Each command prints JSON, or one line per reason and exit status 1. `image` needs root to read the whole ROOT.
"""
from pathlib import Path
import argparse
import json
import re
import shlex
import subprocess
import sys
import tempfile

IMAGE = Path(__file__).resolve().parents[1] / "image"
sys.path.insert(0, str(IMAGE))

from ferox_image import early_boot, initramfs, kernel, modules, roots  # noqa: E402
from ferox_image.documents import Diagnostic, Refusal, refuse, sha256  # noqa: E402
from ferox_image.lock import Lock, decode  # noqa: E402

PROFILE = IMAGE / "profile"
INVENTORY = "var/lib/pacman/local"


class Inputs:
    """The reviewed records and the profile that every check starts from."""

    def __init__(self):
        self.policy = early_boot.decode((IMAGE / "early-boot.json").read_bytes())
        self.review = kernel.decode_review((IMAGE / "kernel/review.json").read_bytes())
        self.baseline = kernel.decode_baseline((IMAGE / "kernel/baseline.json").read_bytes())
        self.options = kernel.bound_configuration(self.baseline, (IMAGE / "kernel/config.x86_64").read_bytes())
        self.lock: Lock = decode((IMAGE / "inputs.lock.json").read_bytes())
        self.required = early_boot.early_modules(self.policy, self.review)

    def commands(self) -> list[str]:
        """The kernel command line of every boot entry."""
        found = re.findall(r"^APPEND (.+)$", (PROFILE / "syslinux/syslinux.cfg").read_text(), re.MULTILINE)
        for path in sorted((PROFILE / "efiboot/loader/entries").glob("*.conf")):
            found += re.findall(r"^options\s+(.+)$", path.read_text(), re.MULTILINE)
        return found

    def configured_payload(self) -> tuple[str, str]:
        """The format and compression that the profile asks mksquashfs for."""
        text = (PROFILE / "profiledef.sh").read_text()
        form = re.search(r'^airootfs_image_type="(\w+)"$', text, re.MULTILINE)[1]
        words = shlex.split(re.search(r"^airootfs_image_tool_options=\((.+)\)$", text, re.MULTILINE)[1])
        return form, words[words.index("-comp") + 1]

    def consoles(self) -> dict[str, list[str]]:
        return {command: re.findall(r"\bconsole=(\w+)", command) for command in self.commands()}


def shared_checks(inputs: Inputs, places: early_boot.Places) -> dict:
    """What holds for a planned and for a finished image alike."""
    policy, review = inputs.policy, inputs.review
    targets = early_boot.live_targets(policy)
    result = {"sequence": [early_boot.sequence(policy, review, target, places) for target in targets],
              "volatile": {target: early_boot.volatile_backend(policy, review, target, places, inputs.commands())
                           for target in targets}}
    records = {name: early_boot.console_record(policy, review, name, places) for name in policy.consoles}
    problems = [Diagnostic("unobservable-start", "/consoles", f"{command!r}: {', '.join(names)}",
                           related=tuple(policy.consoles))
                for command, names in inputs.consoles().items() if "ttyS0" not in names or set(names) - records.keys()]
    problems += [Diagnostic("unobservable-start", f"/consoles/{name}", "shows nothing during "
                            + ", ".join(record["unobservable"]), subject=name)
                 for name, record in records.items() if record["decision"] == "hold"]
    if problems:
        raise Refusal(problems)
    return result | {"consoles": records}


def plan(packages: Path) -> dict:
    inputs = Inputs()
    package = kernel.locked_kernel(inputs.baseline, inputs.lock)
    file = packages / package.filename
    if sha256(file.read_bytes()) != package.digest:
        raise refuse("digest-mismatch", "/package/digest", "is not the locked kernel package", subject=package.key)
    tree = modules.select_tree(*modules.package_files(file), inputs.baseline.build)
    early = modules.closure(tree, inputs.required, inputs.baseline.build.vermagic)
    encoding = initramfs.ENCODINGS[inputs.policy.archive]
    if inputs.configured_payload() != inputs.policy.payload:
        raise refuse("unreviewed-payload", "/payload", f"the profile packs {'/'.join(inputs.configured_payload())}")
    places = early_boot.Places(inputs.options, frozenset(module.path for module in early.modules),
                               frozenset(tree.files.values()))
    return {"kernel": package.digest, "index": modules.index(tree),
            "archive": initramfs.check_encoding(encoding[0], inputs.options),
            "payload": early_boot.check_payload(*inputs.policy.payload, inputs.options),
            "payloadMatrix": early_boot.payload_matrix(inputs.options),
            "modules": modules.encodings(early, modules.decoders(inputs.options)),
            "companions": modules.companions(tree, early),
            "firmware": {module.name: list(module.info["firmware"]) for module in early.modules
                         if "firmware" in module.info},
            "absentFirmware": {name: reason for (_, name), reason in inputs.policy.absent_firmware.items()},
            "transports": [early_boot.controller_graph(item, tree) for item in inputs.policy.transports],
            **shared_checks(inputs, places)}


def transition(before: Path, after: Path) -> dict:
    """For the review of another kernel. Neither package has to be the locked one."""
    required = Inputs().required
    trees = [modules.select_tree(*modules.package_files(path)) for path in (before, after)]
    return {"releases": [tree.release for tree in trees],
            **modules.transition(*(modules.closure(tree, required) for tree in trees))}


def early_firmware(inputs: Inputs, archive: initramfs.Archive, root: Path, owners: dict[str, str]) -> list[dict]:
    """The files that the kernel itself reads from the archive, compared with the package they come from."""
    review = {package.name: package.redistribution for package in inputs.lock.packages if package.target == "image"}
    rows, found = [], []
    for item in inputs.policy.early_firmware:
        member = archive.members.get(item.name)
        parts = sorted((path for path in (root / item.source).glob("??-??-??")), key=lambda path: path.name.encode())
        strangers = [path for path in parts if owners.get(path.relative_to(root).as_posix(), "").split(" ")[0] != item.package]
        if member is None:
            found.append(Diagnostic("missing-firmware", f"/{item.name}", "is not in the initramfs", subject=item.name,
                                    related=(item.consumer,)))
        elif strangers or member.content != b"".join(path.read_bytes() for path in parts):
            found.append(Diagnostic("unknown-origin", f"/{item.name}", f"is not made of the files of {item.package}",
                                    subject=item.name, related=(item.consumer,)))
        else:
            rows.append({"name": item.name, "consumer": item.consumer, "files": len(parts), "digest": sha256(member.content),
                         "package": owners[parts[0].relative_to(root).as_posix()], "review": review[item.package]})
    if found:
        raise Refusal(found)
    return rows


def driver_firmware(inputs: Inputs, archive: initramfs.Archive, early: modules.Closure, release: str,
                    owners: dict[str, str]) -> list[dict]:
    """The files that early drivers ask for. One that lies only in the root is there too late."""
    review = {package.name: package.redistribution for package in inputs.lock.packages if package.target == "image"}
    content = {name: member.content for name, member in archive.members.items()}
    origins = {path: {"package": owner, "review": review.get(owner.split(" ")[0], "not a package")}
               for path, owner in owners.items() if path in content}
    late = {name for module in early.modules for name in module.info.get("firmware", ())
            if any(path in owners and path not in content for path in modules.firmware_paths(release, name))}
    return modules.firmware_ledger(release, early, content, origins, late, inputs.policy.absent_firmware)


def late_firmware(inputs: Inputs, archive: initramfs.Archive, root: Path, owners: dict[str, str],
                  early: set[str | None]) -> dict:
    """Everything else that is firmware. It stays in the root, and each package needs a stated reason."""
    review = {package.name: package.redistribution for package in inputs.lock.packages if package.target == "image"}
    counts: dict[str, int] = {}
    for path in (root / modules.FIRMWARE).rglob("*"):
        if path.is_file() or path.is_symlink():
            owner = owners.get(path.relative_to(root).as_posix(), "no package").split(" ")[0]
            counts[owner] = counts.get(owner, 0) + 1
    problems = [Diagnostic("undisposed-firmware", "/firmware/late", "has firmware in the root, but no entry", subject=name)
                for name in sorted(counts.keys() - inputs.policy.late_firmware.keys())]
    problems += [Diagnostic("leaked-firmware", f"/{name}", "optional firmware is in the initramfs", subject=name)
                 for name, member in archive.members.items()
                 if name.startswith(modules.FIRMWARE) and member.kind != "directory" and name not in early]
    if problems:
        raise Refusal(problems)
    return {name: {"files": counts.get(name, 0), "disposition": "optional, only in the root", "reason": reason,
                   "review": review[name]} for name, reason in inputs.policy.late_firmware.items()}


def image(root: Path, file: Path, payload: Path) -> dict:
    inputs = Inputs()
    policy, build = inputs.policy, inputs.baseline.build
    data = file.read_bytes()
    archive = initramfs.read_archive(data)
    encodings = [encoding for encoding, _ in archive.segments]
    if encodings != ["none", policy.archive]:
        raise refuse("unreviewed-encoding", "/archive", f"has the parts {', '.join(encodings)}")
    with payload.open("rb") as stream:
        packed = early_boot.read_payload(stream.read(96))
    if packed != policy.payload:
        raise refuse("unreviewed-payload", "/payload", f"the root is packed as {'/'.join(packed)}")

    source = modules.select_tree(*modules.files_below(root), build)
    tree = modules.beside(initramfs.check_modules(archive, source.release, source), source)
    early = modules.closure(tree, inputs.required, build.vermagic)
    if extra := sorted(tree.files.keys() - set(early.names)):
        raise refuse("unowned-member", "/modules", "no early driver needs them", related=tuple(extra))
    installed = roots.owners(root, INVENTORY)
    owners = {path: f"{item.name} {item.version}" for path, item in installed.items()}
    # What the profile itself puts into the image.
    overlay = PROFILE / "airootfs"
    owners |= {path.relative_to(overlay).as_posix(): "the Ferox profile" for path in overlay.rglob("*") if path.is_file()}
    firmware = early_firmware(inputs, archive, root, owners)
    ledger = driver_firmware(inputs, archive, early, source.release, owners)
    lookup = {name: modules.read_index(tree.read(name)) for name in ("modules.alias.bin", "modules.builtin.alias.bin")}
    graphs = []
    for transport in policy.transports:
        for item in transport.path:
            if item.driver not in {name for table in lookup.values() for name in modules.find_driver(table, item.alias)}:
                raise refuse("missing-lookup", f"/transports/{transport.id}", f"the index does not lead from "
                             f"{item.device} to {item.driver}", subject=item.driver, related=(item.alias,))
        graphs.append(early_boot.controller_graph(transport, tree))
    known = {item["name"]: (item["package"], item["consumer"]) for item in firmware}
    known |= {item["path"]: (item["package"], item["consumer"]) for item in ledger if item["path"]}
    for module in early.modules:
        path = f"{modules.MODULES}/{tree.release}/{module.path}"
        known[path] = (owners[path], inputs.required.get(module.name)
                       or f"needed by {', '.join(early.users[module.name])}")
    with tempfile.TemporaryDirectory(prefix="ferox-initramfs-") as directory:
        programs = initramfs.check_programs(archive, initramfs.extract(archive, Path(directory)))
    places = early_boot.Places(inputs.options, frozenset(tree.files.values()), frozenset(source.files.values()))
    return {"initramfs": sha256(data), "sizeBytes": len(data), "release": tree.release,
            "encoding": initramfs.check_encoding(initramfs.ENCODINGS[encodings[-1]][0], inputs.options),
            "payload": early_boot.check_payload(*packed, inputs.options),
            "modules": modules.encodings(early, modules.decoders(inputs.options)),
            "lookup": modules.audit_lookup(tree, {name: tree.read(name) for name in tree.names if name.endswith(".bin")}),
            "transports": graphs, "earlyFirmware": firmware + ledger,
            "lateFirmware": late_firmware(inputs, archive, root, owners, {item["path"] for item in ledger}),
            "entry": initramfs.check_entry(archive, policy.entry, programs),
            "directories": initramfs.check_directories(archive, policy.directories),
            "programs": programs,
            "commands": initramfs.check_commands(archive, programs, policy.commands),
            "contents": initramfs.bill_of_materials(archive, policy.contents, known, root, programs, owners,
                                                    policy.directories),
            **shared_checks(inputs, places)}


def compare(first: Path, second: Path) -> dict:
    data = [path.read_bytes() for path in (first, second)]
    parts = [initramfs.read_archive(item).segments for item in data]
    if [encoding for encoding, _ in parts[0]] != [encoding for encoding, _ in parts[1]]:
        raise refuse("different-encoding", "/", "the archives have other parts")
    if found := [item for (_, before), (_, after) in zip(*parts, strict=True)
                 for item in initramfs.compare(before, after)]:
        raise Refusal(found)
    return {"digests": [sha256(item) for item in data], "identical": data[0] == data[1],
            "entries": sum(len(members) for _, members in parts[0])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan").add_argument("--packages", type=Path, required=True)
    finished = commands.add_parser("image")
    for name in ("root", "initramfs", "payload"):
        finished.add_argument(f"--{name}", type=Path, required=True)
    for command, names in (("transition", ("before", "after")), ("compare", ("first", "second"))):
        two = commands.add_parser(command)
        for name in names:
            two.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        match args.command:
            case "plan":
                result = plan(args.packages)
            case "image":
                result = image(args.root, args.initramfs, args.payload)
            case "transition":
                result = transition(args.before, args.after)
            case "compare":
                result = compare(args.first, args.second)
    except Refusal as refusal:
        for diagnostic in refusal.diagnostics:
            print(f"ERROR: {diagnostic}", file=sys.stderr)
        return 1
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
