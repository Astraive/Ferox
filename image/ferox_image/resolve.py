"""Make a build-input lock from the pinned inputs, the pinned package indexes and pacman's own resolution."""
from collections.abc import Mapping
from pathlib import Path
import io
import re
import subprocess
import tarfile
import tempfile

from .documents import Diagnostic, Refusal, canonical_bytes, pointer, refuse, sha256
from .lock import KIND, MISSING, TARGETS, Lock, Snapshot, decode, read_snapshot

RECIPE = "image/chroot-build.sh"  # runs these stages, in this order
STAGES = ("prepare", "build")
KEYRING = "archlinux-keyring"
BUILD_PACKAGES = ("archiso", KEYRING)  # what the prepare stage installs


def pinned_snapshot(inputs: dict) -> Snapshot:
    """Check the snapshot in image/inputs.json before anything is opened or looked up with it.

    Diagnostics use the lock's field names: alias for date, locator for url, digest for sha256.
    """
    found: list[Diagnostic] = []
    value = inputs.get("snapshot", MISSING)
    if value is MISSING:
        raise refuse("missing-identity", "/snapshot", "there is no fixed identity to use")
    if isinstance(value, dict):
        rows = value.get("indexes", [])
        rows = [index_row(row) for row in rows] if isinstance(rows, list) else rows
        value = {"alias": value.get("date"), "indexes": rows}
    snapshot = read_snapshot(found, value)
    if found:
        raise Refusal(found)
    return snapshot


def index_row(row: object) -> object:
    if not isinstance(row, dict):
        return row
    named = {"repository": row.get("repository"), "locator": row.get("url")}
    return named | ({"digest": f"sha256:{row['sha256']}"} if row.get("sha256") else {})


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
    snapshot = pinned_snapshot(inputs)
    indexes = read_indexes(snapshot, contents)
    packages = []
    for target in TARGETS:
        entries = {}
        for line in resolved[target]:
            repository, name = line.split("/")
            entries[name] = repository, indexes[repository][name]
        packages += [package_row(target, repository, fields, entries) for repository, fields in entries.values()]
    bootstrap = inputs["bootstrap"]
    return decode(canonical_bytes({
        "kind": KIND,
        "schemaVersion": 1,
        "architecture": inputs.get("architecture"),
        "snapshot": {"alias": snapshot.alias, "indexes": [vars(index) for index in snapshot.indexes]},
        "recipe": {"revision": recipe["revision"],
                   "operations": [{"id": stage, "path": RECIPE, "digest": recipe["digest"]} for stage in STAGES]},
        "verification": {"policy": policy, "keyring": KEYRING},
        "artifacts": [{
            "role": "bootstrap", "version": bootstrap["release"], "locator": bootstrap["url"],
            "digest": f"sha256:{bootstrap['sha256']}",
            "signature": {"locator": bootstrap["signatureUrl"], "key": bootstrap["signingKeyFingerprint"]},
            "redistribution": "unreviewed",
        }],
        "requested": {target: list(names) for target, names in requested.items()},
        "packages": packages,
    }))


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
