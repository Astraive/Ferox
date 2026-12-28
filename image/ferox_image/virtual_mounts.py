"""Which file systems the kernel itself gives a running live system: image/virtual-mounts.json against a guest's mountinfo.

A file system of a type that the list does not have is storage, such as the medium, the packed root or a disk. It is reported
beside the virtual ones and never judged here, so a disk that is missing or unsupported cannot look like a missing mount.
"""
from collections.abc import Mapping
from dataclasses import dataclass
import fnmatch
import re

from .documents import Diagnostic, Refusal, parse_json
from .lock import Fields


@dataclass(frozen=True)
class Policy:
    mounts: Mapping[str, Mapping]

    @property
    def types(self) -> frozenset[str]:
        return frozenset(kind for entry in self.mounts.values() for kind in entry["types"])

    def entry(self, place: str) -> str | None:
        return next((name for name in self.mounts if fnmatch.fnmatchcase(place, name)), None)


def decode(data: bytes) -> Policy:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion mounts")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    mounts = top.value.get("mounts")
    if not isinstance(mounts, dict):
        top.wrong("wrong-type", "mounts", "must be an object")
        mounts = {}
    for place, entry in mounts.items():
        fields = Fields(found, entry, ("mounts", place), "types essential for", subject=place)
        fields.text("for")
        if not re.fullmatch(r"(/[A-Za-z0-9._-]+)+(/\*)?", place):
            fields.wrong("invalid-value", None, "must be an absolute path without a slash at the end")
        types = fields.value.get("types")
        if not (isinstance(types, list) and types and all(isinstance(kind, str) and kind for kind in types)):
            fields.wrong("wrong-type", "types", "must be a list of file system types")
        if not isinstance(fields.value.get("essential"), bool):
            fields.wrong("wrong-type", "essential", "must be true or false")
        elif fields.value["essential"] and "*" in place:
            fields.wrong("invalid-value", "essential", "a place with a star may be absent")
    if found:
        raise Refusal(found)
    return Policy(mounts)


def rows(mountinfo: str) -> list[tuple[str, str]]:
    """The place and the type of each mount. The text is /proc/self/mountinfo."""
    found = []
    for line in filter(str.strip, mountinfo.splitlines()):
        before, dash, after = line.partition(" - ")
        words = before.split()
        if not dash or len(words) < 6 or not after.split():
            raise Refusal([Diagnostic("damaged-report", "/mountinfo", "a line is not of /proc/self/mountinfo")])
        found.append((re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), words[4]), after.split()[0]))
    return found


def check(policy: Policy, mountinfo: str) -> tuple[dict, list[Diagnostic]]:
    """The virtual mounts, the storage beside them, and what speaks against a usable baseline."""
    mounted = rows(mountinfo)
    virtual = [row for row in mounted if row[1] in policy.types]
    storage = [row for row in mounted if row[1] not in policy.types]
    found = []
    for place, entry in policy.mounts.items():
        kinds = [kind for name, kind in virtual if name == place]
        if entry["essential"] and not kinds:
            other = next((kind for name, kind in storage if name == place), None)
            found.append(Diagnostic("missing-mount", place, f"{f'{other} is' if other else 'nothing is'} mounted there. It has to hold "
                                    f"{entry['for']}", subject=" or ".join(entry["types"])))
    for place, kind in virtual:
        entry = policy.entry(place)
        if entry is None:
            found.append(Diagnostic("unexpected-mount", place, "is in no list of virtual mounts", subject=kind))
        elif kind not in policy.mounts[entry]["types"]:
            found.append(Diagnostic("wrong-type", place, f"has to be {' or '.join(policy.mounts[entry]['types'])}", subject=kind))
    # An automatic mount and what it has mounted are two of different types at one place.
    found += [Diagnostic("mounted-twice", place, "is mounted over itself", subject=kind)
              for place, kind in sorted({row for row in virtual if virtual.count(row) > 1})]
    return {"virtual": sorted(map(list, virtual)), "storage": sorted(map(list, storage)), "usable": not found}, found
