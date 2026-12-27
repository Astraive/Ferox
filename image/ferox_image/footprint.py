"""A separate observation of regular-file payloads in a quiescent, supplied staged root.

Never part of the canonical inventory or packing comparison: allocated blocks are local filesystem observations.
"""
from collections import Counter
from pathlib import Path
import gzip
import json
import os
import posixpath
import stat
import zlib

from . import inventory
from .documents import refuse, sha256

TOTALS = ("regularPaths", "distinctInodes", "logicalPathBytes", "uniqueInodeLogicalBytes", "allocatedEstimateBytes")


def read_ledger(data: bytes) -> dict:
    """Keep even escaped non-UTF-8 inventory names, but refuse duplicate keys and non-JSON numbers."""
    def unique(pairs):
        values = {}
        for key, value in pairs:
            if key in values:
                raise ValueError(f"repeated key {key!r}")
            values[key] = value
        return values

    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        json.dumps(value, allow_nan=False)  # rejects NaN, Infinity and overflow such as 1e999
        if not isinstance(value, dict) or not isinstance(value.get("paths"), dict):
            raise ValueError("expected a ledger with a paths object")
        return value["paths"]
    except (ValueError, RecursionError) as error:
        raise refuse("invalid-ledger", "/paths", str(error)) from error


def text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def packages(value) -> bool:
    return isinstance(value, list) and bool(value) and all(text(name) for name in value) and value == sorted(set(value))


def origin(path: str, rows: inventory.Inventory, entry) -> tuple[str, ...]:
    """Validate the actual root_ledger.account origin shapes, with no invented ownership for a regular path."""
    if isinstance(entry, dict):
        by = entry.get("by")
        if by == "packages" and entry.keys() == {"by", "names"} and packages(entry["names"]):
            return tuple(f"package:{name}" for name in entry["names"])
        if by == "profile" and (entry.keys() == {"by"} or (
                rows[path]["type"] != "directory" and entry.keys() == {"by", "instead", "why"}
                and packages(entry["instead"]) and text(entry["why"]))):
            return ("profile",)
        if by == "build" and entry.keys() == {"by", "producer", "why"} and all(
                text(entry[key]) for key in ("producer", "why")):
            return (f"build:{entry['producer']}",)
        if by == "holds" and entry.keys() == {"by", "path"} and rows[path]["type"] == "directory":
            child = entry["path"]
            if text(child) and child != path and child in rows and (posixpath.dirname(child) or ".") == path:
                return ("holds",)
    raise refuse("invalid-ledger", f"/{path}", "the supplied path origin is not a valid root ownership record")


def fingerprint(status: os.stat_result) -> tuple:
    # Reading a file can change atime; it is not an unstable payload. ctime detects even restored mtimes.
    return (status.st_dev, status.st_ino, status.st_mode, status.st_uid, status.st_gid, status.st_nlink,
            status.st_size, status.st_blocks, status.st_mtime_ns, status.st_ctime_ns)


def observed(tree: Path) -> tuple[inventory.Inventory, dict[str, os.stat_result]]:
    """Capture the stat used by the actual inventory walk, and check every observed path again after hashing."""
    try:
        initial = tree.lstat()
        if not stat.S_ISDIR(initial.st_mode):
            raise refuse("missing-tree", "/", "the supplied staged root must be a directory, not a symlink")
        statuses = {}

        def see(path, status):
            if status.st_dev != initial.st_dev:
                raise refuse("other-filesystem", f"/{path}", "the staged observation does not cross filesystems")
            if path == "." and fingerprint(status) != fingerprint(initial):
                raise refuse("unstable-root", "/", "the root changed before the inventory was read")
            statuses[path] = status

        rows = inventory.take(tree, observe=see)
        # The inventory first lists the names, then reads each row. A nested directory could have gained a name
        # in between, before we captured its stat. Re-list only the observed directories, without entering any
        # new ones, to compare their actual immediate children against the inventory.
        children = {path: set() for path, status in statuses.items() if stat.S_ISDIR(status.st_mode)}
        for path in statuses:
            if path == ".":
                continue
            parent = posixpath.dirname(path) or "."
            if parent not in children:
                raise refuse("unstable-root", f"/{path}", "an observed path no longer has its parent directory")
            children[parent].add(posixpath.basename(path))
        for path, wanted in children.items():
            directory = tree / path
            if fingerprint(statuses[path]) != fingerprint(directory.lstat()):
                raise refuse("unstable-root", f"/{path}", "the directory changed during the observation")
            with os.scandir(directory) as entries:
                if {entry.name for entry in entries} != wanted:
                    raise refuse("unstable-root", f"/{path}", "the directory entries changed during the observation")
        for path, status in statuses.items():
            if fingerprint(status) != fingerprint((tree / path).lstat()):
                raise refuse("unstable-root", f"/{path}", "the path changed during the observation")
        return rows, statuses
    except OSError as error:
        raise refuse("unstable-root", "/", f"the staged root could not be observed consistently: {error}") from error


def measure(tree: Path, frozen: bytes, ledger: bytes) -> dict:
    try:
        expected = gzip.decompress(frozen)
    except (OSError, EOFError, zlib.error) as error:
        raise refuse("invalid-frozen", "/", "the supplied frozen inventory is not readable gzip") from error
    ownership = read_ledger(ledger)
    rows, statuses = observed(tree)
    # Compare the exact representation used by image-root.py review; nothing allocation-specific is put into it.
    if expected != inventory.encode(rows):
        raise refuse("other-inventory", "/", "the observed inventory is not the supplied frozen inventory")
    if ownership.keys() != rows.keys():
        raise refuse("invalid-ledger", "/paths", "the supplied ownership paths do not exactly match the frozen inventory")
    origins = {path: origin(path, rows, entry) for path, entry in ownership.items()}
    totals = Counter({field: 0 for field in TOTALS})
    content, path_owners, inode_owners, inodes = {}, {}, {}, {}

    for path, row in rows.items():
        if row["type"] != "file":
            continue
        status = statuses[path]
        size, blocks = status.st_size, status.st_blocks
        if size < 0 or blocks < 0:
            raise refuse("invalid-stat", f"/{path}", "regular-file size and allocated blocks must be nonnegative")
        inode = (status.st_dev, status.st_ino)
        names = inodes.setdefault(inode, [])
        if row.get("sameFileAs", path) != (names[0] if names else path):
            raise refuse("unstable-root", f"/{path}", "the stat and inventory disagree about hard links")
        names.append(path)
        values = {"regularPaths": 1, "logicalPathBytes": size}
        totals.update(values)
        content.setdefault(row["digest"], Counter({field: 0 for field in TOTALS})).update(values)
        path_owners.setdefault((origins[path], status.st_uid, status.st_gid), Counter()).update(values)

    for names in inodes.values():
        first = names[0]
        status, digest = statuses[first], rows[first]["digest"]
        for name in names[1:]:
            if fingerprint(statuses[name]) != fingerprint(status) or rows[name]["digest"] != digest:
                raise refuse("unstable-root", f"/{name}", "names of the same inode disagree during the observation")
        values = {"distinctInodes": 1, "uniqueInodeLogicalBytes": status.st_size,
                  "allocatedEstimateBytes": status.st_blocks * 512}
        totals.update(values)
        content[digest].update(values)
        # Attribute an inode with several path origins once to their combined set, never to an arbitrary first name.
        owners = tuple(sorted({owner for name in names for owner in origins[name]}))
        inode_owners.setdefault((owners, status.st_uid, status.st_gid), Counter()).update(values)

    def groups(buckets):
        return [{"origins": list(owners), "uid": uid, "gid": gid, **counts}
                for (owners, uid, gid), counts in sorted(buckets.items())]

    return {"kind": "ferox-staged-footprint", "schemaVersion": 1, "scope": "supplied-staged-root",
            "inputs": {"inventoryIdentity": inventory.identity(rows), "frozenSha256": sha256(frozen),
                       "ledgerSha256": sha256(ledger)},
            "totals": dict(totals), "byPathOwner": groups(path_owners), "byInodeOwner": groups(inode_owners),
            "byContent": [{"digest": digest, **counts} for digest, counts in sorted(content.items())],
            "limitations": [
                "Only regular-file payloads: excludes directory, symlink, other special-file and filesystem metadata costs.",
                "Allocated estimate is st_blocks times 512, once per observed (device, inode); same-byte independent inodes count separately.",
                "This is not unique physical extents, reflink/dedup accounting, compressed SquashFS/ISO size, or guest evidence.",
                "The frozen inventory and path origins are supplied records, not independent proof of an approved candidate or package provenance.",
                "Requires a quiescent isolated staged tree, not a hostile or active tree; checks observed path changes, not an atomic filesystem snapshot."]}
