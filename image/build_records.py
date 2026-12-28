#!/usr/bin/env python3
"""Input lookup, image checks, package lock and receipt for scripts/build-iso.sh."""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import gzip
import hashlib
import json
import os
import re
import stat
import sys
import tarfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ferox_image import build_stages  # noqa: E402
from ferox_image.acquire import origins  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import Lock, decode  # noqa: E402
from ferox_image.workspace import STAGES  # noqa: E402

INPUTS = HERE / "inputs.json"
INPUT_LOCK = HERE / "inputs.lock.json"


class RecordError(Exception):
    pass


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def lookup(inputs: dict, dotted: str) -> str:
    """Return one value. A null or a missing key prints as an empty string or fails, respectively."""
    value = inputs
    for key in dotted.split("."):
        value = value[int(key)] if isinstance(value, list) else value[key]
    if isinstance(value, (dict, list)):
        raise RecordError(f"{dotted} is not a single value")
    return "" if value is None else str(value)


def read_index(path: Path, repository: str) -> dict[str, dict]:
    """Read a pacman repository index: one desc file per package, '%KEY%' lines followed by values."""
    packages = {}
    with tarfile.open(path) as archive:
        for member in archive:
            if not member.isfile() or not member.name.endswith("/desc"):
                continue
            text = archive.extractfile(member).read().decode("utf-8")
            fields = dict(block.split("\n", 1) for block in text.strip().split("\n\n") if "\n" in block)
            packages[fields["%NAME%"]] = {
                "name": fields["%NAME%"],
                "base": fields.get("%BASE%", fields["%NAME%"]),
                "version": fields["%VERSION%"],
                "repository": repository,
                "architecture": fields["%ARCH%"],
                "filename": fields["%FILENAME%"],
                "sha256": fields["%SHA256SUM%"],
                "licenseMetadata": fields.get("%LICENSE%", "").split("\n"),
            }
    return packages


def lock_packages(installed: str, indexes: dict[str, dict], cache: Path) -> list[dict]:
    """Match "pacman -Q" output against the pinned indexes and the package files actually used."""
    locked = []
    for line in installed.splitlines():
        name, version = line.split()
        package = indexes.get(name)
        if package is None:
            raise RecordError(f"{name} {version} is installed but not in the pinned snapshot")
        if package["version"] != version:
            raise RecordError(f"{name} is {version}, but the pinned snapshot has {package['version']}")
        path = cache / package["filename"]
        if not path.is_file():
            raise RecordError(f"{path.name} is installed, but its package file is not in the cache")
        if sha256(path) != package["sha256"]:
            raise RecordError(f"{path.name} does not match the SHA-256 in the pinned index")
        locked.append(package)
    if not locked:
        raise RecordError("the installed package list is empty")
    return sorted(locked, key=lambda package: package["name"])


def check_recipe(lock: Lock) -> list[str]:
    """The files that run as the lock's operations must be the ones it was made for."""
    return [f"{operation.path} is not the one that the input lock names for {operation.id}"
            for operation in lock.recipe.operations
            if operation.digest != f"sha256:{sha256(HERE.parent / operation.path)}"]


def check_image_list(installed: str, lock: Lock) -> None:
    """The image must hold every locked package of its list, and nothing else."""
    present = dict(line.split() for line in installed.splitlines())
    locked = {package.name: package.version for package in lock.packages if package.target == "image"}
    if wrong := sorted(name for name in present.keys() | locked.keys() if present.get(name) != locked.get(name)):
        raise RecordError("the image is not the locked one: " + ", ".join(
            f"{name} is {present.get(name, 'absent')}, not {locked.get(name, 'absent')}" for name in wrong))


def write_lock(args, inputs: dict) -> None:
    check_image_list(args.image_list.read_text(), decode(INPUT_LOCK.read_bytes()))
    indexes = {}
    # pacman takes a package from the first repository that has it, so earlier ones win.
    for entry in reversed(inputs["snapshot"]["indexes"]):
        path = args.indexes / f"{entry['repository']}.db"
        if sha256(path) != entry["sha256"]:
            raise RecordError(f"{path} changed after it was verified")
        indexes.update(read_index(path, entry["repository"]))
    lock = {"schemaVersion": 1, "snapshot": inputs["snapshot"]["date"], "architecture": inputs["architecture"],
            "packages": lock_packages(args.image_list.read_text(), indexes, args.cache)}
    if args.environment_list:
        # The bootstrap tarball's own packages have no package file here unless they were
        # upgraded, so these are only checked by version.
        environment = []
        for line in args.environment_list.read_text().splitlines():
            name, version = line.split()
            if indexes.get(name, {}).get("version") != version:
                raise RecordError(f"build environment: {name} {version} is not the pinned snapshot's version")
            environment.append({"name": name, "version": version})
        lock["buildEnvironment"] = environment
    write_json(args.output, lock)


def check_environment(root: Path, lock: Lock) -> list[str]:
    """Compare the packages of the prepared build system with the locked ones. Nothing may be extra or absent."""
    locked = {package.name: package.version for package in lock.packages if package.target == "build"}
    present = {}
    for path in (root / "var/lib/pacman/local").glob("*/desc"):
        name, version, release = path.parent.name.rsplit("-", 2)
        present[name] = f"{version}-{release}"
    return [f"build system: {name} is {present.get(name, 'absent')}, but the input lock has {locked.get(name, 'none')}"
            for name in sorted(locked.keys() | present.keys()) if locked.get(name) != present.get(name)]


def check_root(root: Path) -> list[str]:
    """Return what is wrong with a finished live root. mkarchiso only warns, or says nothing, about these."""
    problems = []

    def read(path: str) -> str:
        try:
            return (root / path).read_text(encoding="utf-8")
        except FileNotFoundError:
            problems.append(f"/{path} is missing")
            return ""

    if "ID=ferox" not in read("usr/lib/os-release").splitlines():
        problems.append("/usr/lib/os-release does not say ID=ferox")
    if read("etc/hostname").strip() != "ferox":
        problems.append("/etc/hostname is not ferox")
    if "Ferox" not in read("etc/issue"):
        problems.append("/etc/issue does not name Ferox")
    if read("etc/machine-id").strip() != "uninitialized":
        problems.append("/etc/machine-id would be the same on every machine")

    accounts = [line.split(":") for line in read("etc/shadow").splitlines()]
    if "root" not in {fields[0] for fields in accounts}:
        problems.append("/etc/shadow has no root entry")
    problems += [f"account {fields[0]} is not locked" for fields in accounts if not fields[1].startswith(("!", "*"))]

    for pattern in ("etc/ssh/ssh_host_*", "etc/pacman.d/gnupg/private-keys-v1.d/*", "etc/pacman.d/gnupg/secring.gpg"):
        problems += [f"/{path.relative_to(root)} is a secret shared by every copy" for path in root.glob(pattern)]
    units = root / "etc/systemd/system"
    for link in units.rglob("*"):
        if link.is_symlink() and str(link.readlink()) != "/dev/null" and re.search(r"sshd|wait-online", link.name):
            problems.append(f"{link.name} is enabled")

    installer = root / "usr/local/bin/ferox-install"
    if not installer.is_file() or not installer.stat().st_mode & 0o111:
        problems.append("/usr/local/bin/ferox-install is missing or not executable")
    if not list(root.glob("usr/lib/modules/*/vmlinuz")):
        problems.append("no kernel under /usr/lib/modules for the installer")
    # Written at runtime, and only there while Arch ships the microcode as a file in /boot.
    may_be_absent = {"/var/lib/ferox/pacman-keyring-ready", "/usr/share/ferox/live/boot/intel-ucode.img"}
    for line in read("usr/share/ferox/live-only.txt").splitlines():
        path = root / line.lstrip("/")
        if line not in may_be_absent and not path.is_symlink() and not path.exists():
            problems.append(f"live-only.txt lists {line}, which is not in the image")
    return problems


def license_table(root: Path, packages: list[dict]) -> tuple[str, list[str]]:
    """List each package's license and where its text is in the image, and name packages without one."""
    lines, problems = [], []
    texts = root / "usr/share/licenses/spdx"

    def common_text(name: str) -> str | None:
        """Older recipes still use names from before SPDX."""
        name = {"GPL": "GPL-2.0-or-later", "GPL2": "GPL-2.0-only", "GPL3": "GPL-3.0-only", "LGPL": "LGPL-2.1-or-later",
                "LGPL2.1": "LGPL-2.1-only", "LGPL3": "LGPL-3.0-only"}.get(name, name)
        found = sorted(texts.rglob(f"{name}.txt"))
        return str(found[0].relative_to(root)) if found else None

    for package in packages:
        listing = root / "var/lib/pacman/local" / f"{package['name']}-{package['version']}" / "files"
        own = [line for line in listing.read_text(encoding="utf-8").splitlines()
               if line.startswith("usr/share/licenses/") and not line.endswith("/")]
        declared = " AND ".join(package["licenseMetadata"])
        common = [name for name in re.findall(r"[A-Za-z0-9][A-Za-z0-9.+-]*", declared)
                  if name not in ("AND", "OR", "WITH")]
        found = [path for path in map(common_text, common) if path]
        if not own and len(found) < len(common):
            problems.append(f"{package['name']} ({declared}) has no license text in the image")
        folders = sorted({str(Path(path).parent) for path in own})
        lines.append(f"{package['name']} {package['version']}\n  license: {declared}\n  text: "
                     + ", ".join(f"/{path}" for path in (folders or found) or [])
                     + ("" if own or len(found) == len(common) else "; the rest is with the source code"))
    return "\n".join(lines) + "\n", problems


def write_licenses(args) -> None:
    table, problems = license_table(args.root, json.loads(args.lock.read_text())["packages"])
    args.output.write_text(
        "Packages in this Ferox image, their licenses as Arch Linux records them, and where the license texts\n"
        "are in the running or installed system.\n\n" + table, encoding="utf-8")
    for problem in problems:
        print(f"::warning::{problem}")


def completed_job(job: dict) -> None:
    """Require the ordered boundaries recorded by the builder, not merely the presence of its files."""
    stages = job.get("completed") if isinstance(job, dict) else None
    if (not isinstance(job, dict) or job.get("kind") != "ferox-build-job"
            or type(job.get("schemaVersion")) is not int or job["schemaVersion"] != 1
            or not isinstance(stages, list) or len(stages) != len(STAGES)
            or any(not isinstance(row, dict) or row.get("stage") != stage
                   or not isinstance(row.get("made"), str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", row["made"])
                   for stage, row in zip(STAGES, stages))):
        raise RecordError("the job does not have the ordered completed stages and their seals")


def readback(path: Path) -> dict:
    """Hash and count one staged file, refusing an observed change during the read.

    The build's stage boundary is responsible for stopping the writer. These checks do not prove that no
    other process has the file open; the independent finished-medium records must also match these bytes.
    """
    def identity(info):
        return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    before = path.lstat()
    if not stat.S_ISREG(before.st_mode):
        raise RecordError(f"{path.name} is not a regular file")
    if before.st_size == 0:
        raise RecordError(f"{path.name} is empty")
    fingerprint = identity(before)
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as stream:
        if identity(os.fstat(stream.fileno())) != fingerprint:
            raise RecordError(f"{path.name} changed during readback")
        while data := stream.read(1024 * 1024):
            digest.update(data)
            size += len(data)
            if size > before.st_size:
                raise RecordError(f"{path.name} changed during readback")
        if (size != before.st_size or identity(os.fstat(stream.fileno())) != fingerprint
                or identity(path.lstat()) != fingerprint):
            raise RecordError(f"{path.name} changed during readback")
    return {"filename": path.name, "sha256": digest.hexdigest(), "sizeBytes": size}


def check_readback(image: dict, record: dict, kind: str, field: str, name: str) -> None:
    witness = record.get(field) if isinstance(record, dict) else None
    if (not isinstance(record, dict) or record.get("kind") != kind
            or type(record.get("schemaVersion")) is not int or record["schemaVersion"] != 1
            or not isinstance(witness, dict) or type(witness.get("bytes")) is not int
            or witness["bytes"] != image["sizeBytes"] or witness.get("digest") != f"sha256:{image['sha256']}"
            or (field == "image" and witness.get("filename") != image["filename"])):
        raise RecordError(f"the {name} record does not describe the staged ISO's bytes")


def write_receipt(args, inputs: dict) -> None:
    lock = json.loads(args.lock.read_text())
    versions = {package["name"]: package["version"] for package in lock["packages"]}
    job = json.loads((args.job / "job.json").read_text())
    completed_job(job)
    admission, plan, tools, acquisition = (json.loads((args.job / name).read_text()) for name in (
        "inputs/admission.json", "plan.json", "tools.json", "acquisition.json"))
    contents = json.loads(gzip.decompress(args.contents.read_bytes()))
    payload, authored = (json.loads((args.job / name).read_text()) for name in ("build/payload.json", "authoring.json"))
    stages = build_stages.join(build_stages.decode((HERE / "build-stages.json").read_bytes()),
                               (HERE / "chroot-build.sh").read_text(encoding="utf-8"), tools,
                               {row["name"]: row["version"] for row in lock["buildEnvironment"]})
    image = readback(args.iso)
    check_readback(image, authored, "ferox-medium-authoring", "iso", "authoring")
    check_readback(image, contents, "ferox-image-contents", "image", "contents")
    write_json(
        args.output, {
            "schemaVersion": 2,
            "kind": "ferox-image-build",
            "status": "prototype; not signed, published or supported",
            "finishedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "image": {**image, "volumeLabel": args.label},
            "source": {"revision": args.revision or None, "modified": args.modified == "yes", "inputsSha256": sha256(INPUTS)},
            "architecture": inputs["architecture"],
            "firmware": [row["row"].removeprefix(f"{inputs['architecture']}-") for row in plan["rows"]],
            "build": {
                "id": job["build"], "job": job["identity"], "components": job["components"], "resumed": job["resumed"],
                "root": {row["stage"]: row["made"] for row in job["completed"]}["prepare"]
            },
            "sourceDateEpoch": args.epoch,
            "inputs": {
                "snapshot": inputs["snapshot"],
                "archiso": inputs["archiso"],
                "bootstrap": inputs["bootstrap"],
                "lock": {
                    "identity": admission["lock"], "policy": admission["policy"], "admissionSha256": sha256(
                        args.job / "inputs/admission.json"), "admitted": len(admission["inputs"])
                },
                "objects": origins(acquisition),
            },
            "contents": {
                "filename": args.contents.name, "sha256": sha256(args.contents), "root": contents["root"]["identity"],
                "paths": len(contents["root"]["paths"]), "medium": contents["media"]["identity"]
            },
            "packing": {key: payload[key] for key in ("frozen", "paths", "objects", "packed", "readBack", "settings")},
            "medium": {key: authored[key] for key in ("identity", "transports", "payload", "volume")},
            "targets": [row["row"] for row in plan["rows"]],
            "tools": tools,
            "stages": stages,
            "packageLock": {"filename": args.lock.name, "sha256": sha256(args.lock), "packages": len(lock["packages"])},
            "kernel": versions["linux"],
            "microcode": versions["intel-ucode"],
            "verified": [
                "every boot mode of the profile is an approved row of image/targets.json",
                "every index, package and the bootstrap system had the digest of image/inputs.lock.json before each stage",
                "the bootstrap system is signed by the pinned release key, and every package by a packager of the locked "
                "keyring; pacman checked the packages again",
                "no package holds a program for another processor outside the paths that image/targets.json declares",
                "the build system had exactly the packages and versions of image/inputs.lock.json",
                "the build system's tools are those of image/toolchain.json",
                "the image has exactly the packages of image/inputs.lock.json",
                "image prepared and assembled without network access",
                "Intel microcode is in the initramfs",
                "every path of the root is from a locked package, the profile or a named step of the build",
                "every link of the root leads into it, every number of an owner has a name there, and every program finds its libraries",
                "the live user reached a shell in the staged root and started its commands, without a kernel of the image",
                "the root was the reviewed one before and after it was packed, and the packed root is the same, unpacked",
                "every setting of mksquashfs is one of image/packed-root.json",
                "the medium has the files of image/media-layout.json and no others, with one root",
                "every file of the medium has one name for each reader, and no two regions overlap",
                "the kernel, the initramfs, the root and the boot loaders on the medium are the staged ones",
            ],
            "notVerified": [
                "booting or installing (see the boot and install receipts)",
                "bit-for-bit reproducibility: one build cannot show it (see scripts/image-contents.py compare)",
                "the content of build environment packages: their versions match the pinned index, but what came with the "
                "bootstrap system is covered only by that tarball's signature and digest",
                "redistribution review of the included packages",
            ],
        })


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("get")
    get.add_argument("key")
    check = commands.add_parser("check-root")
    check.add_argument("root", type=Path)
    commands.add_parser("check-recipe")
    environment = commands.add_parser("check-environment")
    environment.add_argument("root", type=Path)
    licenses = commands.add_parser("licenses")
    licenses.add_argument("root", type=Path)
    licenses.add_argument("--lock", type=Path, required=True)
    licenses.add_argument("--output", type=Path, required=True)
    lock = commands.add_parser("lock")
    lock.add_argument("--indexes", type=Path, required=True)
    lock.add_argument("--cache", type=Path, required=True)
    lock.add_argument("--image-list", type=Path, required=True)
    lock.add_argument("--environment-list", type=Path)
    lock.add_argument("--output", type=Path, required=True)
    receipt = commands.add_parser("receipt")
    receipt.add_argument("--iso", type=Path, required=True)
    receipt.add_argument("--lock", type=Path, required=True)
    receipt.add_argument("--label", required=True)
    receipt.add_argument("--epoch", type=int, required=True)
    receipt.add_argument("--contents", type=Path, required=True)
    receipt.add_argument("--job", type=Path, required=True, help="the job directory, with the records of its stages")
    receipt.add_argument("--revision", default="")
    receipt.add_argument("--modified", choices=("yes", "no"), required=True)
    receipt.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        inputs = json.loads(INPUTS.read_text(encoding="utf-8"))
        if args.command == "get":
            print(lookup(inputs, args.key))
        elif args.command == "lock":
            write_lock(args, inputs)
        elif args.command == "licenses":
            write_licenses(args)
        elif args.command == "receipt":
            write_receipt(args, inputs)
        else:
            if args.command == "check-root":
                problems = check_root(args.root)
            else:
                locked = decode(INPUT_LOCK.read_bytes())
                problems = (check_recipe(locked) if args.command == "check-recipe"
                            else check_environment(args.root, locked))
            for problem in problems:
                print(f"ERROR: {problem}", file=sys.stderr)
            return 1 if problems else 0
    except (RecordError, Refusal, OSError, KeyError, IndexError, ValueError, tarfile.TarError) as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
