"""Where every file of a finished root comes from: a locked package, the profile, or a known generator."""
from collections.abc import Iterable, Mapping
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
import os

from . import (account_residue, closure, inventory, live_session, live_state, live_terminal, lock as input_lock, native_root, roles,
               root_ledger)
from .documents import Diagnostic, Refusal, parse_json, pointer
from .lock import Fields, Lock
from .native_root import Contributions

LOCAL = "var/lib/pacman/local"
GENERATED = {"by": str, "why": str}
ATTRIBUTES = {"why": str, "values": dict}
DECISION = {"mode": str, "owner": int, "group": int, "why": str}
CHANGED = {"why": str, "may": list}
PROPERTIES = ("absent", "digest", "group", "mode", "owner", "target", "time", "type")


def decode(data: bytes) -> dict[str, dict]:
    """Read image/root-files.json: what is reviewed about paths that are not simply as their package made them."""
    found: list[Diagnostic] = []
    parts = {"generated": GENERATED, "changed": CHANGED, "replaced": str, "sharedFiles": str, "sharedDirectories": DECISION,
             "links": str, "attributes": ATTRIBUTES, "programs": str}
    top = Fields(found, parse_json(data), (), " ".join(("schemaVersion", *parts)))
    if top.value.get("schemaVersion") != 2:
        top.wrong("unknown-version", "schemaVersion", "only version 2 is defined")
    for part, shape in parts.items():
        rows = top.value.get(part)
        if not isinstance(rows, dict):
            top.wrong("wrong-type", part, "must be an object")
        elif shape is str and not all(isinstance(reason, str) and reason for reason in rows.values()):
            top.wrong("missing-reason", part, "must be an object of patterns with a reason each")
        elif isinstance(shape, dict):
            for path, row in rows.items():
                if not isinstance(row, dict) or {key: type(value) for key, value in row.items()} != shape or "" in row.values():
                    found.append(
                        Diagnostic("missing-field", pointer(part, path), f"must have exactly {', '.join(shape)}", subject=path))
                elif shape is CHANGED and (not row["may"] or not all(name in PROPERTIES for name in row["may"])):
                    found.append(
                        Diagnostic("unknown-property", pointer(part, path, "may"), f"must name some of {', '.join(PROPERTIES)}",
                                   subject=path))
    if found:
        raise Refusal(found)
    return top.value


def installed_packages(root: Path) -> dict[str, str]:
    present = {}
    for path in (root / LOCAL).glob("*/desc"):
        name, version, release = path.parent.name.rsplit("-", 2)
        present[name] = f"{version}-{release}"
    return present


def check_packages(root: Path, lock: Lock) -> list[Diagnostic]:
    locked = {package.name: package.version for package in lock.packages if package.target == "image"}
    present = installed_packages(root)
    return [Diagnostic("package-mismatch", f"/{LOCAL}",
                       f"the root has {present.get(name, 'none')}, the input lock has {locked.get(name, 'none')}",
                       subject=name)
            for name in sorted(locked.keys() | present.keys()) if locked.get(name) != present.get(name)]


def records(root: Path) -> dict[str, bytes]:
    """The list of files that pacman keeps for each package of a root, by the package's name."""
    return {path.parent.name.rsplit("-", 2)[0]: path.read_bytes() for path in sorted((root / LOCAL).glob("*/mtree"))}


def check_packaged(rows: Mapping[str, dict], contributed: Contributions, own: Iterable[str], changed: Mapping[str, Mapping],
                   decisions: Mapping[str, Mapping]) -> list[Diagnostic]:
    """Each packaged path must be as its package made it: bytes, link, owner, mode and time. The profile may replace some.

    A review names the properties that may differ. Another one is refused, and so is a name for one that does not differ.
    """
    declared = {path: next(iter(by.values())) for path, by in contributed.items()}
    for path in decisions.keys() & declared.keys():
        declared[path] = declared[path] | {key: decisions[path][key] for key in native_root.AGREED}
    own, found, seen = set(own), [], {pattern: set() for pattern in changed}
    for item in (item for item in inventory.package_deltas(declared, rows) if item.subject not in own):
        patterns = [pattern for pattern in changed if fnmatchcase(item.subject, pattern)]
        differs = set(item.related) if item.subject in rows else {"absent"}
        for pattern in patterns:
            seen[pattern] |= differs
        left = differs.difference(*(changed[pattern]["may"] for pattern in patterns))
        if left:
            found.append(replace(item, related=tuple(sorted(left))) if patterns else item)
    return found + [
        Diagnostic("reviewed-but-unchanged", f"/{pattern}", "is as its package made it, so it needs no reason", subject=pattern,
                   related=tuple(left)) for pattern, row in sorted(changed.items()) if (left := sorted(set(row["may"]) - seen[pattern]))]


def files(root: Path) -> list[str]:
    """Every file and link, by its path in the root. Directories have no content of their own."""
    found = []
    for directory, folders, names in os.walk(root):
        here = Path(directory)
        names += [name for name in folders if (here / name).is_symlink()]
        found += [(here / name).relative_to(root).as_posix() for name in names]
    return sorted(found)


def check_overlay(root: Path, overlay: Path) -> list[Diagnostic]:
    """Every file of the profile has to be in the root, unchanged."""
    found = []
    for path in files(overlay):
        source, copy = overlay / path, root / path
        if not copy.is_symlink() and not copy.is_file():
            found.append(Diagnostic("missing-file", f"/{path}", "is in the profile, but not in the root"))
        elif source.is_symlink() != copy.is_symlink() or (
                source.readlink() != copy.readlink() if source.is_symlink() else
                source.read_bytes() != copy.read_bytes()):
            found.append(Diagnostic("changed-file", f"/{path}", "differs from the profile's copy"))
    return found


def reconcile(root: Path, rows: Mapping[str, dict], overlay: Path, reviewed: Mapping[str, Mapping],
              lost: Iterable[str] = ()) -> tuple[dict, list[Diagnostic]]:
    """The whole account of a root: origins, links, owners, attributes and needs. Returns it with everything that is wrong."""
    contributed = native_root.contributions(records(root))
    own = [name for name in inventory.take(overlay) if name != "."]
    origins, found = root_ledger.account(rows, contributed, own, reviewed)
    ledger: dict[str, object] = {"paths": origins}
    for part, check, decisions in (("sharedDirectories", native_root.shared_directories, reviewed["sharedDirectories"]),
                                   ("sharedFiles", native_root.shared_files, reviewed["sharedFiles"])):
        try:
            ledger[part] = check(contributed, decisions)
        except Refusal as refusal:
            found += refusal.diagnostics
    ledger["links"], wrong = root_ledger.check_links(rows, reviewed["links"])
    found += wrong
    tables = [root_ledger.accounts((root / name).read_text(encoding="utf-8")) for name in ("etc/passwd", "etc/group")]
    ledger["owners"], wrong = root_ledger.check_owners(rows, *tables)
    wanted = {
        path: {name: value for name, value in row["values"].items() if name not in lost}
        for path, row in reviewed["attributes"].items()
    }
    found += wrong + root_ledger.check_attributes(rows, {path: values for path, values in wanted.items() if values})
    ledger["programs"], wrong = closure.check(root, rows, reviewed["programs"])
    return ledger, [*found, *wrong, *check_overlay(root, overlay), *check_packaged(
        rows, contributed, files(overlay), reviewed["changed"], reviewed["sharedDirectories"])]


def command(rows: Mapping[str, dict], search: Iterable[str], name: str) -> str | None:
    """The file that a shell would start for this name."""
    return next((place for directory in search if (place := closure.resolve(rows, f"{directory}/{name}"))), None)


def baseline(steps: Iterable[Mapping], ledger: Mapping[str, dict], rows: Mapping[str, dict], commands: Iterable[str],
             search: Iterable[str], tables: Mapping[str, Mapping[str, dict]]) -> dict[str, dict]:
    """The reviewed minimum in one sorted sheet: why each package is there, who brings each command, and what may start.

    A package is "requested" when the profile lists it, and otherwise says which package needs it. A unit that a package
    brings and that does not start is "installed", so that having a service and starting it stay two things.
    """
    def owner(path: str) -> list[str]:
        row = ledger.get(path, {})
        return row.get("names") or [row.get("by", "nobody")]

    packages = {step["package"].rpartition("/")[2]: {"version": step["version"], "for": step["for"]} for step in steps}
    where = {name: command(rows, search, name) for name in commands}
    units = {}
    for manager, table in tables.items():
        directories = (live_session.SYSTEM if manager == "system" else live_session.USER).directories
        for unit, row in table.items():
            place = next((f"{directory}/{unit}" for directory in directories if f"{directory}/{unit}" in rows), None)
            units[f"{manager}/{unit}"] = {"from": owner(place) if place else ["systemd, or a template"], "state": row["state"],
                                          **({"reason": row["reason"], "startedBy": row["by"]} if "by" in row else {})}
    return {"packages": dict(sorted(packages.items())),
            "commands": {name: {"path": place, "from": owner(place) if place else []} for name, place in sorted(where.items())},
            "services": dict(sorted(units.items()))}


def review(image: Path, root: Path, rows: Mapping[str, dict] | None = None,
           lost: Iterable[str] = ()) -> tuple[dict, list[Diagnostic]]:
    """Everything that a finished root must agree with, from the documents in the repository's image directory.

    `lost` names attributes that the root cannot have any more, because it was packed in between.
    """
    policy = live_session.decode((image / "live-session.json").read_bytes())
    inputs = input_lock.decode((image / "inputs.lock.json").read_bytes())
    state = live_state.decode((image / "live-state.json").read_bytes())
    terminal = live_terminal.decode((image / "live-terminal.json").read_bytes())
    units = live_session.units_of(policy, root)
    residue, wrong = account_residue.check(root)
    rows = inventory.take(root) if rows is None else rows
    ledger, found = reconcile(root, rows, image / "profile/airootfs", decode((image / "root-files.json").read_bytes()), lost)
    ledger["roles"], optional = roles.report(**roles.of_root(image, root, rows, ledger["programs"]["needs"], inputs, policy))
    return ledger | {"accounts": residue}, [
                    *live_session.check(policy, root), *wrong, *optional,
                    *live_state.check_writers(state, *live_state.writers(units)),
                    *live_state.check_log(state, root), *live_terminal.check_shell(terminal, root),
                    *live_terminal.check_commands(terminal, root),
                    *live_terminal.check_consoles(terminal, image / "profile", units), *check_packages(root, inputs), *found]
