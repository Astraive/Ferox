"""What every program of a root needs before it can start: its interpreter and its libraries, all from that root.

The programs are read, not started. The root's own inventory decides what is there, so a file of the building computer
can never stand in.
"""
from collections.abc import Iterable, Mapping
from pathlib import Path
import posixpath
import re

from . import linkage
from .assets import elf_machine
from .documents import Diagnostic
from .root_ledger import lead, match

SEARCH = ("usr/local/sbin", "usr/local/bin", "usr/bin")
MACHINE = "x86_64"
PROGRAM_TYPES = (2, 3)  # an ELF file that is started, or loaded by one. The others are parts for a linker.


def first_line(head: bytes) -> list[str]:
    """The interpreter of a script and its argument, as the kernel splits them."""
    return head[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split(None, 1) if head[:2] == b"#!" else []


def read(root: Path, rows: Mapping[str, dict]) -> tuple[dict[str, linkage.Dynamic], dict[str, str]]:
    """All ELF files with what they ask for, and all executable scripts with their interpreter."""
    programs, scripts = [], {}
    for path, row in rows.items():
        if row["type"] != "file" or "sameFileAs" in row:
            continue
        with (root / path).open("rb") as stream:
            head = stream.read(256)
        if elf_machine(head[:20]) == MACHINE:  # the BIOS boot loader's modules are for another one
            if int.from_bytes(head[16:18], "little") in PROGRAM_TYPES:
                programs.append(path)
        elif int(row["mode"], 8) & 0o111 and (words := first_line(head)):
            # "env" looks for its argument on the search path, so that is what the script needs.
            scripts[path] = words[1].removeprefix("-S").split()[0] if posixpath.basename(
                words[0]) == "env" and len(words) > 1 else words[0]
    return linkage.read_all(root, programs), scripts


def resolve(rows: Mapping[str, dict], name: str) -> str | None:
    """The file that a program inside the root would open under this name."""
    state, place = lead(rows, name.lstrip("/"))
    return place if state == "found" and rows[place]["type"] == "file" else None


def check(root: Path, rows: Mapping[str, dict], reviewed: Mapping[str, str]) -> tuple[dict, list[Diagnostic]]:
    """Resolve every program. A command whose need is absent is named with it, also when only a library asks for it."""
    programs, scripts = read(root, rows)
    configured = tuple(directory.lstrip("/") for directory in linkage.loader_directories(root))
    needs: dict[str, dict[str, str | None]] = {
        path: {
            word: resolve(rows, word) if "/" in word else next(
                (place for directory in SEARCH if (place := resolve(rows, f"{directory}/{word}"))), None)
        } for path, word in scripts.items()
    }
    for path, dynamic in programs.items():
        own = [
            posixpath.normpath(re.sub(r"\$\{?ORIGIN\}?", "/" + posixpath.dirname(path), item)).lstrip("/")
            for item in dynamic.search
        ]
        needs[path] = {dynamic.interpreter: resolve(rows, dynamic.interpreter)
                       } if dynamic.interpreter and ".so" not in path else {}
        for name in dynamic.needed:
            directories = ("",) if "/" in name else (*own, *configured, "usr/lib")
            needs[path][name] = next((place for directory in directories if (place := resolve(rows, f"{directory}/{name}"))),
                                     None)
    commands = {path for path in needs if int(rows[path]["mode"], 8) & 0o111 and ".so" not in path}
    broken: dict[str, dict[str, str]] = {}  # command: what is absent: who asks for it
    reached = set()
    for path in sorted(commands) + sorted(needs.keys() - commands):
        if path not in commands and path in reached:
            continue
        waiting, seen, loaded = [path], {path}, set()
        for user in waiting:  # in the order in which the loader takes them
            for name, place in needs.get(user, {}).items():
                if place is None:
                    # A library that the program has loaded already is used again, wherever it was found.
                    if name not in loaded:
                        broken.setdefault(path, {})[name] = user
                elif place not in seen:
                    loaded.add(name)
                    seen.add(place)
                    waiting.append(place)
        reached |= seen
    used, found, excused = set(), [], {}
    for path, absent in broken.items():
        if pattern := match(path, reviewed):
            used.add(pattern)
            excused[path] = {"absent": sorted(absent), "why": reviewed[pattern]}
        else:
            found += [
                Diagnostic("unresolved-need", f"/{path}",
                           f"the root does not have {name}" + ("" if user == path else f", which /{user} asks for"), subject=path,
                           related=(name, f"/{user}")) for name, user in absent.items()
            ]
    found += [
        Diagnostic("unneeded-review", f"/{pattern}", "nothing is absent for it", subject=pattern) for pattern in reviewed
        if pattern not in used
    ]
    return {"commands": len(commands), "scripts": len(scripts), "libraries": len(needs) - len(commands), "excused": excused,
            "needs": {path: needs[path] for path in sorted(needs)}}, found


def chain(report: Mapping, path: str) -> dict[str, str]:
    """Everything that one command needs, directly or not."""
    waiting, result = [path], {}
    for user in waiting:
        for name, place in report["needs"].get(user, {}).items():
            if place and name not in result:
                result[name] = place
                waiting.append(place)
    return dict(sorted(result.items()))
