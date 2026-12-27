"""What a directory tree holds, path by path, and how two trees differ. See docs/architecture/clean-builds.md.

The order is that of the bytes of the names, so it is the same under every locale. Names are never folded or
composed: two that look alike stay two rows. The one property that is normalized is a time later than that of the build's
source, which becomes that time. Everything else is reported as it is.
"""
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
import gzip
import json
import os
import re
import stat
import unicodedata

from .acquire import file_digest
from .documents import Diagnostic, Refusal, refuse, sha256

TYPES = {stat.S_IFREG: "file", stat.S_IFDIR: "directory", stat.S_IFLNK: "link", stat.S_IFIFO: "fifo",
         stat.S_IFSOCK: "socket", stat.S_IFCHR: "character", stat.S_IFBLK: "block"}
CONTENT = ("type", "digest", "target", "device")  # the rest describes a path: mode, owner, group, time, attributes
Inventory = dict[str, dict]


def take(tree: Path, *, observe: Callable[[str, os.stat_result], None] | None = None) -> Inventory:
    """Every path below a directory, and the directory itself as ".". Names that are no UTF-8 keep their bytes."""
    if not tree.is_dir():
        raise refuse("missing-tree", "/", f"{tree} is not a directory")
    first: dict[tuple[int, int], str] = {}
    result = {".": _row(tree, ".", first, observe)}
    paths = []
    for place, directories, files in os.walk(tree, onerror=_fail):
        paths += [os.path.relpath(os.path.join(place, name), tree) for name in (*directories, *files)]
    for name in sorted(paths, key=os.fsencode):
        result[name] = _row(tree / name, name, first, observe)
    return result


def _fail(error: OSError):
    raise error


def _row(path: Path, name: str, first: dict[tuple[int, int], str],
         observe: Callable[[str, os.stat_result], None] | None = None) -> dict:
    status = path.lstat()
    if observe is not None:
        observe(name, status)  # optional separate observation; never a property of the frozen inventory
    row = {"type": TYPES[stat.S_IFMT(status.st_mode)], "mode": f"{stat.S_IMODE(status.st_mode):04o}",
           "owner": status.st_uid, "group": status.st_gid, "time": int(status.st_mtime)}
    if row["type"] == "link":
        row["target"] = os.readlink(path)
    elif row["type"] in ("character", "block"):
        row["device"] = f"{os.major(status.st_rdev)}:{os.minor(status.st_rdev)}"
    elif row["type"] == "file":
        row["digest"] = file_digest(path)
        # Another name of a file that came before. Names outside of the tree are not its matter.
        if (known := first.setdefault((status.st_dev, status.st_ino), name)) != name:
            row["sameFileAs"] = known
    if row["type"] != "link" and (names := os.listxattr(path)):
        row["attributes"] = {key: os.getxattr(path, key).hex() for key in sorted(names)}
    return row


def normalized(inventory: Mapping[str, dict], epoch: int) -> Inventory:
    """The tree as mksquashfs packs it: what was written during the build has the time of the build's source."""
    return {name: row | {"time": min(row["time"], epoch)} for name, row in inventory.items()}


def late(inventory: Mapping[str, dict], epoch: int) -> list[str]:
    """What was written during the build and still has the time of that. Empty for a finished tree."""
    return [name for name, row in inventory.items() if row["time"] > epoch]


def finish(tree: Path, epoch: int, inventory: Mapping[str, dict], drift: Iterable[Diagnostic] = ()) -> Inventory:
    """Give everything that the build wrote the time of its source, and return the inventory after that.

    This is the last step before a tree is packed, and a second run of it finds nothing to do. `drift` is what was found
    about files of packages: with any, the tree is not touched, so that a changed package cannot look like a finished one.
    """
    if problems := tuple(drift):
        raise Refusal(problems)
    for name in late(inventory, epoch):
        os.utime(tree / name, (epoch, epoch), follow_symlinks=False)
    return normalized(inventory, epoch)


def encode(inventory: Mapping[str, dict]) -> bytes:
    """One row per path. Bytes that are no UTF-8 are escaped as lone surrogates, so no name is lost or merged."""
    rows = [f"{json.dumps(name)}: {json.dumps(row, sort_keys=True)}" for name, row in inventory.items()]
    return ("{\n" + ",\n".join(rows) + "\n}\n").encode("ascii")


def identity(inventory: Mapping[str, dict]) -> str:
    return sha256(encode(inventory))


def look_alikes(names: Mapping[str, object]) -> list[tuple[str, ...]]:
    """Names that a file system without case, or one that composes letters, would put into one."""
    folded: dict[str, list[str]] = {}
    for name in names:
        folded.setdefault(unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold()), []).append(name)
    return sorted(tuple(group) for group in folded.values() if len(group) > 1)


def differences(before: Mapping[str, dict], after: Mapping[str, dict]) -> list[dict]:
    """Each path that differs, and in which properties. `kind` is content for what a path holds, else metadata."""
    found = []
    for name in sorted(before.keys() | after.keys(), key=os.fsencode):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        if old is None or new is None:
            found.append({"path": name, "kind": "content", "change": "added" if old is None else "removed"})
            continue
        fields = {key: [old.get(key), new.get(key)] for key in sorted(old.keys() | new.keys())
                  if old.get(key) != new.get(key)}
        found.append({"path": name, "kind": "content" if fields.keys() & set(CONTENT) else "metadata",
                      "change": "changed", "fields": fields})
    return found


# --- What pacman's packages declare ------------------------------------------------


def parse_mtree(data: bytes) -> Inventory:
    """The files of one package, from the .MTREE that pacman keeps for it."""
    kinds = {"file": "file", "dir": "directory", "link": "link"}
    defaults: dict[str, str] = {}
    result: Inventory = {}
    for line in gzip.decompress(data).decode("utf-8").splitlines():
        name, *words = line.split()
        values = dict(word.partition("=")[::2] for word in words)
        if name == "/set":
            defaults |= values
        elif name.startswith("./") and not re.fullmatch(r"\./\.[A-Z]+", name):  # not pacman's own data, like ./.PKGINFO
            values = defaults | values
            row = {"type": kinds[values["type"]], "mode": f"{int(values['mode'], 8):04o}",
                   "owner": int(values["uid"]), "group": int(values["gid"]), "time": int(float(values["time"]))}
            if row["type"] == "link":
                row["target"] = unescaped(values["link"].encode())
            elif row["type"] == "file":
                row["digest"] = "sha256:" + values["sha256digest"]
            result[unescaped(name[2:].encode())] = row
    return result


def unescaped(name: bytes) -> str:
    """mtree(5) and the kernel's mount table write blanks and some other bytes as a backslash and three octal digits."""
    return os.fsdecode(re.sub(rb"\\([0-7]{3})", lambda match: bytes([int(match[1], 8)]), name))


def package_deltas(declared: Mapping[str, dict], present: Mapping[str, dict]) -> list[Diagnostic]:
    """Where a tree differs from what a package declares for its paths. Extra paths and attributes are not its matter."""
    found = []
    for name, row in declared.items():
        have = present.get(name)
        # Later steps add files to a packaged directory, so its time says nothing.
        fields = [key for key in row if have is None or have.get(key) != row[key]
                  and not (key == "time" and row["type"] == "directory")]
        if fields:
            has = "it is not there" if have is None else ", ".join(f"{key} is {have.get(key)}, not {row[key]}"
                                                                   for key in fields)
            found.append(Diagnostic("package-delta", f"/{name}", has, subject=name, related=tuple(fields)))
    return found
