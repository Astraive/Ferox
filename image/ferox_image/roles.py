"""What each locked input is for, and that the start needs none of the optional ones.

The start is followed from its entry points: the kernel, what the initramfs is made of, what systemd starts by itself, and the
login. Each file leads to the interpreter and the libraries that it asks for, each file to its package, and each package to
those that it needs. See docs/architecture/image-root.md.
"""
from collections.abc import Iterable, Mapping
from dataclasses import replace
from fnmatch import fnmatchcase
from pathlib import Path
import posixpath
import re
import shlex

from . import live_session
from .closure import resolve
from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, sha256
from .lock import Fields, Lock, Package
from .native_root import Contributions, contributions

BOOT, INERT, BUILD = "boot-critical native artifact", "inert payload", "build tool, not in the image"


def decode(data: bytes) -> dict[str, dict]:
    """The optional integrations of image/input-roles.json."""
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion kind optional")
    if (top.value.get("schemaVersion"), top.value.get("kind")) != (1, "ferox-input-roles"):
        top.wrong("unknown-version", "kind", "is no list of roles of version 1")
    rows = top.value.get("optional") or {}
    for name, value in rows.items():
        row = Fields(found, value, ("optional", name), "role packages why")
        row.text("role"), row.text("why"), row.strings("packages")
    if found:
        raise Refusal(found)
    return rows


# --- Where the start begins ------------------------------------------------------------


CONFIG = "etc/mkinitcpio.conf"
HOOK_PLACES = ("etc/initcpio", "usr/lib/initcpio")  # mkinitcpio takes the first


def boot_hooks(root: Path) -> list[str]:
    """The hooks that mkinitcpio builds into the initramfs, by its own configuration and the directory beside it."""
    names: list[str] | None = None
    for path in (root / CONFIG, *sorted((root / f"{CONFIG}.d").glob("*.conf"))):
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        for more, listed in re.findall(r"^[ \t]*HOOKS(\+?)=\(([^)]*)\)", text, re.MULTILINE):
            names = [*(names or [] if more else []), *shlex.split(listed, comments=True)]
    if names is None:
        raise Refusal([Diagnostic("unknown-hooks", f"/{CONFIG}", "names no HOOKS, so nobody can say what the initramfs starts")])
    return names


def early(rows: Mapping[str, dict], contents: Iterable[Mapping], hooks: Iterable[str]) -> dict[str, str]:
    """The files of the root that the kernel and the initramfs are.

    The hooks come from mkinitcpio's configuration, so that one which nobody declared counts too. The rest is in the reviewed
    contents of image/early-boot.json.
    """
    found = {path: "the boot loaders start it" for path in rows if fnmatchcase(path, "usr/lib/modules/*/vmlinuz")}
    for name in hooks:
        for part, why in (("install", "mkinitcpio runs it for the initramfs"), ("hooks", "/init runs it")):
            path = next((path for place in HOOK_PLACES if (path := f"{place}/{part}/{name}") in rows), None)
            if path and (place := resolve(rows, path)):
                found[path] = found[place] = f"the initramfs hook {name}: {why}"
    for row in contents:
        source = row.get("source", "")
        for pattern in row["paths"] if source or "generated" not in row else ():
            wanted = f"{source}{pattern}" if source.endswith("/") else source or pattern
            for path in rows:
                if fnmatchcase(path, wanted) and (place := resolve(rows, path)):
                    found[path] = found[place] = f"the initramfs: {row['consumer']}"
    return found


def started(rows: Mapping[str, dict], units: live_session.Units, table: Mapping[str, Mapping]) -> dict[str, str]:
    """The unit files that one manager starts by itself, and the programs that they start."""
    found = {}
    for name, row in table.items():
        if row["state"] != "enabled":
            continue
        base = f"{name.partition('@')[0]}@.{name.rpartition('.')[2]}" if "@" in name else name
        why = f"systemd starts {name}: {row.get('reason') or row.get('by', '')}"
        found |= {place: why for directory in units.manager.directories for unit in {name, base}
                  if (place := resolve(rows, f"{directory}/{unit}"))}
        for key in ("ExecCondition", "ExecStartPre", "ExecStart", "ExecStartPost"):
            for command in units.unit(name).values("Service", key):
                program = (shlex.split(command, posix=False) or [""])[0].lstrip("@-:+!")
                if place := resolve(rows, program) if "/" in program else None:
                    found[place] = why
    return found


# --- The report ---------------------------------------------------------------------------


def report(packages: Iterable[Package], contributed: Contributions, needs: Mapping[str, Mapping[str, str | None]],
           entries: Mapping[str, str], optional: Mapping[str, Mapping], build: Iterable[Package] = ()
           ) -> tuple[dict, list[Diagnostic]]:
    """The role and the consumer of each input, the boot closure, and every edge from it to an optional input."""
    known = {package.name: package for package in packages}
    side = {name: integration for name in known for integration, row in optional.items()
            if any(fnmatchcase(name, pattern) for pattern in row["packages"])}
    reached: dict[str, str] = {}  # package: why the start needs it
    found, seen, waiting = [], set(entries), [(path, why) for path, why in sorted(entries.items())]

    def edge(name: str, place: str, why: str, asked: str) -> bool:
        """Note that the start reaches a package. An optional one ends the way there."""
        if name in side:
            found.append(Diagnostic("boot-needs-optional", f"/{place}", f"{why}, and that needs {asked}, which only the "
                                    f"{optional[side[name]]['role']} brings. The start needs a native replacement, or a new decision",
                                    subject=known[name].key, related=(asked,)))
            return False
        reached.setdefault(name, why)
        return True

    for path, why in waiting:
        owners = contributed.get(path, {})
        if any([not edge(name, path, why, f"/{path}") for name in owners]):
            continue
        for asked, place in sorted(needs.get(path, {}).items()):
            if place is None or place in seen:
                continue
            if any(name in side for name in contributed.get(place, {})):
                for name in contributed[place]:
                    edge(name, path, why, asked)
                continue
            seen.add(place)
            waiting.append((place, f"/{path} asks for {posixpath.basename(asked)}"))
    queue = sorted(reached)
    for name in queue:
        for need in known[name].requires:
            if need in known and need not in reached and edge(need, f"packages/{name}", f"the package {name} is in the start", need):
                queue.append(need)
    dependents = {name: sorted(package.name for package in known.values() if name in package.requires) for name in known}
    inputs = {}
    for name, package in sorted(known.items()):
        role = BOOT if name in reached else optional[side[name]]["role"] if name in side else INERT
        inputs[package.key] = {"role": role, "consumer": reached.get(name) or (
            f"needed by {', '.join(dependents[name])}" if dependents[name] else "the list of the profile")}
    inputs |= {package.key: {"role": BUILD, "consumer": "scripts/build-iso.sh"} for package in build}
    closure = [f"{known[name].key} {known[name].version} {known[name].digest}" for name in sorted(reached)]
    return {"inputs": inputs, "boot": {"identity": sha256(canonical_bytes(closure)), "packages": closure, "files": len(seen)},
            "optional": sorted(known[name].key for name in side)}, found


def of_root(image: Path, root: Path, rows: Mapping[str, dict], needs: Mapping[str, Mapping], lock: Lock,
            session: live_session.Policy) -> dict:
    """What `report` has to know about a finished root, by its own files and the documents in image/."""
    managers = ((session.system, live_session.units_of(session, root)), (session.user, live_session.user_units_of(session, root)))
    entries = early(rows, parse_json((image / "early-boot.json").read_bytes())["contents"], boot_hooks(root))
    for startup, units in managers:
        entries |= started(rows, units, live_session.service_states(startup, units))
    for program, why in (("usr/bin/login", "agetty starts it for the login"), (session.live_user.shell, "the shell of the login")):
        if place := resolve(rows, program):
            entries.setdefault(place, why)
    records = {path.parent.name.rsplit("-", 2)[0]: path.read_bytes() for path in root.glob("var/lib/pacman/local/*/mtree")}
    return {"packages": [package for package in lock.packages if package.target == "image"], "contributed": contributions(records),
            "needs": needs, "entries": entries, "optional": decode((image / "input-roles.json").read_bytes()),
            "build": [package for package in lock.packages if package.target == "build"]}


HOOK = "etc/initcpio/hooks/made-up"


def with_payload(facts: Mapping, early_files: Mapping[str, str] | None = None) -> dict:
    """The same root with made-up packages of Scud and Glint beside it. `early_files` is what `early` found once the root had
    HOOK too, a boot hook that only Scud's shell can read."""
    row = facts["packages"][0]
    made = {"scud": ("usr/bin/scud", "usr/bin/scud-sh"), "glint": ("usr/bin/glint",)}
    packages = [replace(row, repository="made-up", name=name, base=name, filename=name, version="1-1", digest=f"sha256:{number:064x}",
                        requires=("glibc",)) for number, name in enumerate(made)]
    files = {path: {name: {"type": "file"}} for name, paths in made.items() for path in paths}
    changed = dict(facts) | {"packages": [*facts["packages"], *packages], "contributed": {**facts["contributed"], **files}}
    if early_files:
        changed["entries"] = facts["entries"] | early_files
        changed["needs"] = {**facts["needs"], HOOK: {"/usr/bin/scud-sh": "usr/bin/scud-sh"}}
    return changed
