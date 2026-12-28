"""How the root is packed: which format, with every setting of the writer named, and from exactly the reviewed root.

image/packed-root.json holds the decision and the settings. See docs/architecture/image-root.md.
"""
from collections.abc import Iterable, Mapping, Sequence
import itertools
import re

from . import contents, inventory
from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, refuse, sha256
from .lock import Fields

ORIGINS = ("profile", "mkarchiso", "default")
# The bits of a squashfs superblock, by the option that sets each.
FLAGS = {0x1: "-noI", 0x2: "-noD", 0x8: "-noF", 0x10: "-no-fragments", 0x20: "-tailends", 0x40: "duplicates", 0x80: "exports",
         0x100: "-noX", 0x200: "-no-xattrs", 0x400: "compressor options", 0x800: "-noId"}


def decode(data: bytes) -> dict:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion kind required selected reason candidates writer superblock")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    candidates = top.value.get("candidates") or {}
    for name, row in candidates.items():
        Fields(found, row, ("candidates", name), "fileSystem compression reader keeps note", "size")
    writer = Fields(found, top.value.get("writer"), ("writer",), "program package version environment options noEffect")
    for name, row in (writer.value.get("options") or {}).items():
        Fields(found, row, ("writer", "options", name), "value from", "why").text("from", choices=ORIGINS)
    if found:
        raise Refusal(found)
    return top.value


# --- The format ---------------------------------------------------------------------


def decide(policy: Mapping, options: Mapping[str, str]) -> dict:
    """The decision table. A format counts only when the start's kernel reads it and it keeps what the root needs.

    How small it is comes after that, and decides nothing by itself. The selected one has to be eligible.
    """
    rows = {}
    for name, item in policy["candidates"].items():
        unread = [option for option in item["reader"] if options.get(option, "n") == "n"]
        lost = [need for need in policy["required"] if need not in item["keeps"]]
        rows[name] = {
            "eligible": bool(item["reader"]) and not unread and not lost, "missingReader": unread
            or ([] if item["reader"] else ["Linux has none"]), "loses": lost, "size": item.get("size"), "note": item["note"]
        }
    chosen = policy["selected"]
    if not rows.get(chosen, {}).get("eligible"):
        row = rows.get(chosen, {})
        raise Refusal([Diagnostic("ineligible-format", "/selected", "cannot be the format of the root", subject=chosen,
                                  related=(*row.get("missingReader", ("unknown",)), *row.get("loses", ())))])
    return {"selected": chosen, "reason": policy["reason"], "table": rows}


# --- The writer ----------------------------------------------------------------------


def option_names(help_text: str) -> list[str]:
    """The options that the writer itself says it has."""
    return sorted(set(re.findall(r"^\s*(-(?:X[a-z]|[a-z])[A-Za-z0-9-]*)", help_text, re.MULTILINE)))


def call(arguments: str) -> list[str]:
    """The options of the writer's call, from its arguments with a null byte after each. One root goes into one new file."""
    words = arguments.split("\0")[:-1]
    places = list(itertools.takewhile(lambda word: not word.startswith("-"), words))
    if len(places) != 2 or not places[1].endswith("/airootfs.sfs"):
        raise refuse("other-call", "/writer", "was not told to pack one root into one file", subject="mksquashfs",
                     related=tuple(places))
    return words[2:]


def fingerprint(policy: Mapping, version: str, help_text: str, command: Iterable[str], header: Mapping) -> dict:
    """Every setting that decides the bytes, with its origin, and one digest over them.

    The writer's own list of options is compared with the reviewed one, so that a default which nobody has looked at stops
    the build, also after an update. The options of the call and the superblock have to say what the review says.
    """
    writer, found = policy["writer"], []
    if version != writer["version"]:
        found.append(
            Diagnostic("other-writer", "/writer/version", f"the build has {version}, the review is of {writer['version']}",
                       subject=writer["program"]))
    known = {*writer["options"], *writer["noEffect"]}
    found += [Diagnostic("unresolved-option", f"/writer/options/{name}", "the writer has this setting, and nobody reviewed its "
                         "default", subject=name) for name in option_names(help_text) if name not in known]
    given: dict[str, str] = {}
    words = list(command)
    for number, word in enumerate(words):
        if word.startswith("-"):
            value = words[number + 1] if number + 1 < len(words) and not words[number + 1].startswith("-") else "set"
            given[word] = value
    for name, value in given.items():
        row = writer["options"].get(name)
        if name not in writer["noEffect"] and (row is None or row["from"] == "default" or row["value"] != value):
            found.append(Diagnostic("unresolved-option", f"/writer/options/{name}", f"was given as {value}, the review has "
                                    f"{row and row['value']}", subject=name))
    found += [Diagnostic("unresolved-option", f"/writer/options/{name}", "is reviewed as given, and was not", subject=name)
              for name, row in writer["options"].items() if row["from"] != "default" and name not in given]
    present = {key: header[key] for key in policy["superblock"]}
    found += [
        Diagnostic("other-packing", f"/superblock/{key}", f"is {present[key]}, not {policy['superblock'][key]}", subject=key)
        for key in present if present[key] != policy["superblock"][key]
    ]
    if found:
        raise Refusal(found)
    settings = {"program": f"{writer['package']} {version}", "environment": writer["environment"],
                "options": {name: row["value"] for name, row in writer["options"].items()}, "superblock": present}
    return {"fingerprint": sha256(canonical_bytes(settings)), **settings}


def comparable(runs: Sequence[Mapping], varying: Iterable[str]) -> None:
    """Measurements say something about a setting only when nothing else was different: not the root, not another setting."""
    found, varying, first = [], set(varying), runs[0]
    for number, run in enumerate(runs[1:], 1):
        if run["input"] != first["input"]:
            found.append(Diagnostic("other-input", f"/runs/{number}/input", "packed another root, so its size and its time say "
                                    "nothing about the settings", subject=run["id"], related=(first["input"], run["input"])))
        if run["class"] != first["class"]:
            found.append(Diagnostic("other-class", f"/runs/{number}/class", "ran on another kind of computer",
                                    subject=run["id"], related=(first["class"], run["class"])))
        for name in sorted({*first["settings"], *run["settings"]} - varying):
            pair = str(first["settings"].get(name)), str(run["settings"].get(name))
            if pair[0] != pair[1]:
                found.append(Diagnostic("other-setting", f"/runs/{number}/settings/{name}", "is another one, so the runs are no "
                                        f"controls for {', '.join(sorted(varying))}", subject=run["id"], related=pair))
    if found:
        raise Refusal(found)


def flags(number: int) -> list[str]:
    return [name for bit, name in FLAGS.items() if number & bit]


# --- The generation --------------------------------------------------------------------


def check_frozen(frozen: Mapping[str, dict], now: Mapping[str, dict]) -> None:
    """The staged root has to be the reviewed one, before and after the writer has read it."""
    problems = [
        Diagnostic(
            "changed-after-review", f"/{row['path']}", f"{', '.join(row.get('fields', [row['change']]))} changed after the "
            "inventory was frozen; the packed root is void", subject=row["path"]) for row in inventory.differences(frozen, now)
    ]
    if problems:
        raise Refusal(problems)


def objects(rows: Mapping[str, dict]) -> int:
    """How many separate files, directories and links a tree has. Two names of one file count once."""
    return sum("sameFileAs" not in row for row in rows.values())


def generation(frozen: Mapping[str, dict], after: Mapping[str, dict], packed: Mapping[str, dict], header: Mapping,
               settings: Mapping, not_kept: Mapping[str, str]) -> dict:
    """The log of one packing, after checking that the packed root is the frozen one: each path once, and nothing else."""
    check_frozen(frozen, after)
    planned, lost = contents.without_attributes(frozen, not_kept)
    if problems := contents.reconcile(planned, packed):
        raise Refusal(problems)
    if header["inodes"] != objects(frozen):
        raise Refusal([
            Diagnostic("other-count", "/packed", f"has {header['inodes']} objects, the inventory {objects(frozen)}",
                       subject="inodes")
        ])
    return {
        "kind": "ferox-payload-generation", "schemaVersion": 1, "frozen": inventory.identity(frozen), "paths": len(frozen),
        "objects": header["inodes"], "packed": header["digest"], "readBack": inventory.identity(packed), "notKept": sorted(lost),
        "settings": dict(settings)
    }
