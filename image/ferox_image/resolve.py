"""Make a build-input lock from the pinned inputs, the pinned package indexes and pacman's own resolution."""
from collections.abc import Mapping
from pathlib import Path
import hashlib
import io
import re
import subprocess
import tarfile
import tempfile

from .documents import Diagnostic, Refusal, canonical_bytes, pointer, refuse, sha256
from .lock import KIND, MISSING, TARGETS, Fields, Lock, Snapshot, decode, read_artifact, read_snapshot

RECIPE = "image/chroot-build.sh"  # runs these stages, in this order
STAGES = ("prepare", "build")
KEYRING = "archlinux-keyring"
# The prepare stage brings every package of the bootstrap system to the snapshot and adds archiso, so the build system
# is what these need. The bootstrap system itself is Arch's "base" and "arch-install-scripts".
BUILD_PACKAGES = ("arch-install-scripts", "archiso", KEYRING, "base")


def recipe_of(data: bytes) -> dict[str, str]:
    """Identify the recipe by its own bytes. The revision is git's id of the file, so any clone that has the file can
    look it up, and a rewrite of the history that keeps the file keeps the lock."""
    return {"revision": "git-sha1:" + hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest(), "digest": sha256(data)}


def pinned_inputs(inputs: object) -> tuple[Snapshot, dict]:
    """Check image/inputs.json before anything is opened or looked up with it. Returns the bootstrap as a lock row.

    Diagnostics use the lock's field names: alias for date, locator for url, digest for sha256, version for release.
    """
    found: list[Diagnostic] = []
    top = Fields(found, inputs, (), "schemaVersion architecture snapshot bootstrap", "archiso")
    version = top.value.get("schemaVersion", 1)
    if type(version) is not int or version != 1:
        raise refuse("unsupported-schema-version", "/schemaVersion",
                     f"{version!r} is not supported; this reader knows 1")
    snapshot = renamed(top.value.get("snapshot", MISSING), {"date": "alias"})
    if isinstance(snapshot, dict) and isinstance(snapshot.get("indexes"), list):
        snapshot["indexes"] = [renamed(row, {"url": "locator", "sha256": "digest"}) for row in snapshot["indexes"]]
    bootstrap = renamed(top.value.get("bootstrap", MISSING),
                        {"release": "version", "url": "locator", "sha256": "digest"})
    if isinstance(bootstrap, dict):
        signature = {name: bootstrap.pop(old) for name, old in (("locator", "signatureUrl"),
                                                                ("key", "signingKeyFingerprint")) if old in bootstrap}
        bootstrap |= {"role": "bootstrap", "signature": signature, "redistribution": "unreviewed"}
    checked = read_snapshot(found, snapshot)
    read_artifact(found, bootstrap, ("bootstrap",))
    if found:
        raise Refusal(found)
    return checked, bootstrap


def renamed(row: object, names: Mapping[str, str]) -> object:
    """Spell an object of image/inputs.json as the lock does. A digest that is still empty counts as missing."""
    if not isinstance(row, dict):
        return row
    return {names.get(key, key): f"sha256:{value}" if key == "sha256" else value
            for key, value in row.items() if key != "sha256" or value}


def read_indexes(snapshot: Snapshot, contents: Mapping[str, bytes]) -> dict[str, dict[str, dict[str, list[str]]]]:
    """Read each pacman index: its packages by name, each with the values of its "%KEY%" blocks."""
    indexes = {}
    for number, index in enumerate(snapshot.indexes):
        data = contents[index.repository]
        if sha256(data) != index.digest:
            raise refuse("digest-mismatch", pointer("snapshot", "indexes", number, "digest"),
                         f"the index file is {sha256(data)}", subject=f"index:{index.repository}")
        packages = indexes[index.repository] = {}
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for member in archive:
                if member.isfile() and member.name.endswith("/desc"):
                    blocks = archive.extractfile(member).read().decode("utf-8").strip().split("\n\n")
                    fields = {name: values for name, *values in (block.split("\n") for block in blocks)}
                    packages[fields["%NAME%"][0]] = fields
    return indexes


def pacman_resolve(config: Path, contents: Mapping[str, bytes], names: tuple[str, ...]) -> list[str]:
    """Ask pacman what these packages need on an empty system. Returns "repository/name" lines."""
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / "sync").mkdir()
        (Path(directory) / "local").mkdir()
        for repository, data in contents.items():
            (Path(directory) / "sync" / f"{repository}.db").write_bytes(data)
        return subprocess.run(["pacman", "--config", config, "--dbpath", directory, "--noconfirm", "-Sp",
                               "--print-format", "%r/%n", *names],
                              check=True, stdout=subprocess.PIPE, text=True).stdout.split()


def build_lock(inputs: dict, contents: Mapping[str, bytes], requested: Mapping[str, tuple[str, ...]],
               resolved: Mapping[str, list[str]], recipe: Mapping[str, str], policy: str) -> Lock:
    """Describe every resolved package by its entry in the pinned index. The result has passed decode()."""
    snapshot, bootstrap = pinned_inputs(inputs)
    indexes = read_indexes(snapshot, contents)
    packages = []
    for target in TARGETS:
        entries = {}
        for line in resolved[target]:
            repository, name = line.split("/")
            entries[name] = repository, indexes[repository][name]
        packages += [package_row(target, repository, fields, entries) for repository, fields in entries.values()]
    lock = decode(canonical_bytes({
        "kind": KIND,
        "schemaVersion": 1,
        "architecture": inputs.get("architecture"),
        "snapshot": {"alias": snapshot.alias, "indexes": [vars(index) for index in snapshot.indexes]},
        "recipe": {"revision": recipe["revision"],
                   "operations": [{"id": stage, "path": RECIPE, "digest": recipe["digest"]} for stage in STAGES]},
        "verification": {"policy": policy, "keyring": KEYRING},
        "artifacts": [bootstrap],
        "requested": {target: list(names) for target, names in requested.items()},
        "packages": packages,
    }))
    # The build checks this file by its own pin, so the pin must be the package that the snapshot gives.
    if "archiso" in inputs:
        pin = renamed(inputs["archiso"], {"sha256": "digest"})
        resolved = [{"version": package.version, "filename": package.filename, "digest": package.digest}
                    for package in lock.packages if (package.target, package.name) == ("build", "archiso")]
        if not isinstance(pin, dict) or [{key: pin.get(key) for key in ("version", "filename", "digest")}] != resolved:
            raise refuse("conflicting-pin", "/archiso", f"the pin is not what the snapshot gives the build: {resolved}")
    return lock


def package_row(target: str, repository: str, fields: dict[str, list[str]], entries: dict) -> dict:
    name = fields["%NAME%"][0]
    return {
        "target": target, "repository": repository, "name": name, "version": fields["%VERSION%"][0],
        "architecture": fields["%ARCH%"][0], "base": fields.get("%BASE%", [name])[0],
        "filename": fields["%FILENAME%"][0], "size": int(fields["%CSIZE%"][0]),
        "digest": f"sha256:{fields['%SHA256SUM%'][0]}", "licenses": fields.get("%LICENSE%", []),
        "requires": sorted({provider(f"{target}:{repository}/{name}", need, entries)
                            for need in fields.get("%DEPENDS%", [])}),
        "redistribution": "unreviewed",
    }


def provider(user: str, need: str, entries: dict) -> str:
    """Name the resolved package that meets a dependency. pacman has already compared the versions."""
    name = re.split("[<>=]", need)[0]
    if name in entries:
        return name
    providers = sorted(candidate for candidate, (_, fields) in entries.items()
                       if name in (re.split("[<>=]", offer)[0] for offer in fields.get("%PROVIDES%", [])))
    if len(providers) != 1:
        raise refuse("ambiguous-provider" if providers else "missing-package", "/packages",
                     f"{user} needs {need}, and the resolved set has {len(providers)} providers", subject=user,
                     related=tuple(providers))
    return providers[0]
