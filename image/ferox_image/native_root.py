"""What the locked packages put into an empty root: in which order, and which of them contribute each path.

Read from the packages before anything is unpacked, so that a contradiction stops the build instead of the last writer
winning. See docs/architecture/image-root.md.
"""
from collections.abc import Iterable, Mapping
from pathlib import Path
import re

from . import inventory
from .archives import opened
from .documents import Diagnostic, Refusal, refuse, sha256
from .lock import Lock, Package

RECORD = ".MTREE"
AGREED = ("mode", "owner", "group")  # what the packages that share a directory have to say alike
# What everything else in the image stands on: the accounts, the C library with its loader, the shell and the first program.
CORE = ("/etc/passwd", "/usr/bin/bash", "/usr/lib/ld-linux-x86-64.so.2", "/usr/lib/libc.so.6", "/usr/lib/systemd/systemd")
Contributions = dict[str, dict[str, dict]]  # path: package: what it declares


# --- The order --------------------------------------------------------------------


def plan(packages: Iterable[Package], mandatory: Iterable[str]) -> dict:
    """One extraction step for every package that a mandatory one needs, each after what it needs itself.

    Packages that need each other share a place in that order, so they are taken by name. A package that no mandatory
    one needs has no step, and the row says who asked for it.
    """
    known, mandatory = {package.name: package for package in packages}, tuple(sorted(mandatory))
    if missing := sorted({name for name in mandatory if name not in known}
                         | {need for package in known.values() for need in package.requires if need not in known}):
        raise Refusal(Diagnostic("missing-package", "/packages", "is needed and not in the approved set", subject=name,
                                 related=tuple(sorted(package.name for package in known.values() if name in package.requires)))
                      for name in missing)
    wanted: dict[str, str | None] = dict.fromkeys(mandatory)
    queue = list(wanted)
    for name in queue:
        for need in known[name].requires:
            if need not in wanted:
                wanted[need] = name
                queue.append(need)
    steps = []
    for group in groups({name: known[name].requires for name in wanted}):
        for name in group:
            row = {"step": len(steps) + 1, "package": known[name].key, "version": known[name].version,
                   "digest": known[name].digest, "for": wanted[name] or "the list of the profile"}
            steps.append(row | ({"together": [other for other in group if other != name]} if len(group) > 1 else {}))
    excluded = [{
        "package": known[name].key, "requiredBy": sorted(package.key for package in known.values()
                                                         if name in package.requires), "reason": "no mandatory package needs it"
    } for name in sorted(known.keys() - wanted.keys())]
    return {"mandatory": list(mandatory), "steps": steps, "excluded": excluded}


def groups(needs: Mapping[str, Iterable[str]]) -> list[list[str]]:
    """Packages in the order of their needs (Tarjan). Those that need each other come as one group."""
    number: dict[str, int] = {}
    low: dict[str, int] = {}
    open_names: list[str] = []
    result: list[list[str]] = []
    for first in sorted(needs):
        if first in number:
            continue
        work = [(first, iter(sorted(needs[first])))]
        number[first] = low[first] = len(number)
        open_names.append(first)
        while work:
            name, left = work[-1]
            if (need := next(left, None)) is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[name])
                if low[name] == number[name]:
                    place = open_names.index(name)
                    result.append(sorted(open_names[place:]))
                    del open_names[place:]
            elif need not in number:
                number[need] = low[need] = len(number)
                open_names.append(need)
                work.append((need, iter(sorted(needs[need]))))
            elif need in open_names:
                low[name] = min(low[name], number[need])
    return result


def installed_order(log: str) -> list[str]:
    """The packages in the order in which pacman says that it installs them."""
    return re.findall(r"^installing (\S+?)\.\.\.$", log, re.MULTILINE)


def check_order(steps: Iterable[Mapping], needs: Mapping[str, Iterable[str]], installed: Iterable[str]) -> list[Diagnostic]:
    """pacman has to install every step once, nothing else, and nothing before what it needs."""
    planned = {step["package"].rpartition("/")[2]: step for step in steps}
    found, place = [], {}
    for number, name in enumerate(installed):
        if name in place:
            found.append(Diagnostic("repeated-step", "/steps", "was installed twice", subject=name))
        elif name not in planned:
            found.append(Diagnostic("unplanned-package", "/steps", "was installed without a step", subject=name))
        place.setdefault(name, number)
    found += [Diagnostic("missed-step", "/steps", "was not installed", subject=name) for name in planned if name not in place]
    found += [Diagnostic("early-step", "/steps", "was installed before a package that it needs", subject=name, related=(need,))
              for name, step in planned.items() for need in needs[name]
              if name in place and need in place and place[need] > place[name] and need not in step.get("together", ())]
    return found


# --- Who contributes what -----------------------------------------------------------


def record(package: Path) -> bytes:
    """The list of files that a package file starts with. pacman keeps the same bytes in its database."""
    with opened(package) as archive:
        for member in archive:
            if member.name == RECORD:
                return archive.extractfile(member).read()
            if not member.name.startswith("."):
                break
    raise refuse("missing-record", "/", "the package does not list its files", subject=package.name)


def contributions(records: Mapping[str, bytes]) -> Contributions:
    """Every path that a package declares, with all the packages that do. Records go by the package's name."""
    found: Contributions = {}
    for name in sorted(records):
        for path, row in inventory.parse_mtree(records[name]).items():
            found.setdefault(path, {})[name] = row
    return found


def shared_directories(contributed: Contributions, agreed: Mapping[str, Mapping]) -> dict[str, dict]:
    """Every directory of several packages, with all of them and the owner and mode that they agree on.

    Where they do not, `agreed` holds the reviewed decision; without one, the contradiction is refused.
    """
    rows, found = {}, []
    for path, by in contributed.items():
        if len(by) < 2 or any(row["type"] != "directory" for row in by.values()):
            continue
        said = {name: {key: row[key] for key in AGREED} for name, row in by.items()}
        decision = agreed.get(path)
        if len({tuple(values.values()) for values in said.values()}) == 1:
            values = next(iter(said.values()))
            if decision:
                found.append(Diagnostic("unneeded-decision", f"/{path}", "the packages agree about it", subject=path))
        elif decision:
            values = {key: decision[key] for key in AGREED}
        else:
            found.append(
                Diagnostic("directory-conflict", f"/{path}", "packages want another owner or mode for it", subject=path,
                           related=tuple(f"{name}: {row['mode']} {row['owner']}:{row['group']}" for name, row in said.items())))
            continue
        rows[path] = {"packages": list(by), **values}
    found += [Diagnostic("unneeded-decision", f"/{path}", "no two packages have it", subject=path)
              for path in agreed if len(contributed.get(path, ())) < 2]
    if found:
        raise Refusal(found)
    return rows


def shared_files(contributed: Contributions, approved: Mapping[str, str]) -> dict[str, dict]:
    """Every other path of several packages. It needs an approval, and then the same content, owner and mode in each."""
    rows, found = {}, []
    for path, by in contributed.items():
        if len(by) < 2 or all(row["type"] == "directory" for row in by.values()):
            continue
        said = {name: row.get("digest") or row.get("target") or row["type"] for name, row in by.items()}
        related = tuple(f"{name}: {content}" for name, content in said.items())
        if path not in approved:
            found.append(Diagnostic("unapproved-collision", f"/{path}", "several packages have it, and none of them wins by "
                                    "being last", subject=path, related=related))
        elif len(set(said.values())) > 1:
            found.append(Diagnostic("different-content", f"/{path}", "its approval is for one content", subject=path,
                                    related=related))
        elif len({tuple(row[key] for key in AGREED) for row in by.values()}) > 1:
            found.append(
                Diagnostic("different-metadata", f"/{path}", "its approval is for one owner and mode", subject=path,
                           related=tuple(f"{name}: {row['mode']} {row['owner']}:{row['group']}" for name, row in by.items())))
        else:
            rows[path] = {"packages": list(by), "content": next(iter(said.values())), "reason": approved[path]}
    found += [Diagnostic("unneeded-approval", f"/{path}", "no two packages have it", subject=path)
              for path in approved if len(contributed.get(path, ())) < 2]
    if found:
        raise Refusal(found)
    return rows


def locked_owner(contributed: Contributions, lock: Lock, path: str, target: str = "image") -> str:
    """The very package that owns a path. A path that no record names has no owner, whatever its neighbours have."""
    by = contributed.get(path.lstrip("/"), {})
    if len(by) != 1:
        raise refuse("orphan" if not by else "several-owners", path, "no package record names it" if not by else
                     "belongs to more than one package", subject=path, related=tuple(by))
    package = next((item for item in lock.packages if (item.target, item.name) == (target, next(iter(by)))), None)
    if package is None:
        raise refuse("unlocked-owner", path, "its package is not in the input lock", subject=path, related=tuple(by))
    return f"{package.key} {package.version} {package.digest}"


def lookups(contributed: Contributions, lock: Lock, commands: Iterable[str]) -> tuple[dict[str, str], list[Diagnostic]]:
    """The locked package, version and digest of each core file and each command, or why there is none."""
    rows, found = {}, []
    for path in sorted({*CORE, *commands}):
        try:
            rows[path] = locked_owner(contributed, lock, path)
        except Refusal as refusal:
            found += refusal.diagnostics
    return rows, found


def record_digests(records: Mapping[str, bytes]) -> dict[str, str]:
    return {name: sha256(records[name]) for name in sorted(records)}
