"""Where every file of a finished root comes from: a locked package, the profile, or a known generator."""
from collections.abc import Mapping
from fnmatch import fnmatchcase
from pathlib import Path
import os
import re

from . import inventory, live_session, live_state, live_terminal, lock as input_lock
from .documents import Diagnostic, Refusal, parse_json
from .lock import Fields, Lock

LOCAL = "var/lib/pacman/local"
# An optional Ferox profile would leave one of these. The first image has none.
PROFILE_STATE = re.compile(r"(?:etc|usr/share|usr/lib|var/lib)/ferox/(?:profile|desktop)s?(?:/.*|\..*)?"
                           r"|(?:etc|usr/lib)/systemd/(?:system|user)/(?:.*/)?ferox-profile[^/]*")


def decode(data: bytes) -> dict[str, dict[str, str]]:
    """Read image/root-files.json: a pattern and a reason for files that nobody ships, and for changed packaged ones."""
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion generated changed")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    for part in ("generated", "changed"):
        rows = top.value.get(part)
        if not isinstance(rows, dict) or not all(isinstance(reason, str) and reason for reason in rows.values()):
            top.wrong("missing-reason", part, "must be an object of patterns with a reason each")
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


def packaged_files(root: Path) -> set[str]:
    owned = set()
    for listing in (root / LOCAL).glob("*/files"):
        section = ""
        for line in listing.read_text(encoding="utf-8").splitlines():
            if line.startswith("%"):
                section = line
            elif section == "%FILES%" and line and not line.endswith("/"):
                owned.add(line)
    return owned


def check_packaged(root: Path, overlay: Path, changed: Mapping[str, str]) -> list[Diagnostic]:
    """Each packaged path must be as its package made it: bytes, link, owner, mode and time. The profile may replace some."""
    declared: inventory.Inventory = {}
    for record in sorted((root / LOCAL).glob("*/mtree")):
        declared |= inventory.parse_mtree(record.read_bytes())
    own = set(files(overlay))
    found = [item for item in inventory.package_deltas(declared, inventory.take(root)) if item.subject not in own]
    used = {pattern for pattern in changed for item in found if fnmatchcase(item.subject, pattern)}
    return [item for item in found if not any(fnmatchcase(item.subject, pattern) for pattern in changed)] + [
        Diagnostic("reviewed-but-unchanged", f"/{pattern}", "is as its package made it, so it needs no reason", subject=pattern)
        for pattern in sorted(changed.keys() - used)]


def files(root: Path) -> list[str]:
    """Every file and link, by its path in the root. Directories have no content of their own."""
    found = []
    for directory, folders, names in os.walk(root):
        here = Path(directory)
        names += [name for name in folders if (here / name).is_symlink()]
        found += [(here / name).relative_to(root).as_posix() for name in names]
    return sorted(found)


def check_files(root: Path, overlay: Path, generated: Mapping[str, str]) -> list[Diagnostic]:
    found, present = [], files(root)
    packaged, own = packaged_files(root), files(overlay)
    for path in present:
        if PROFILE_STATE.fullmatch(path):
            found.append(Diagnostic("profile-state", f"/{path}", "belongs to an optional profile, and none is selected"))
        elif path not in packaged and path not in own \
                and not any(fnmatchcase(path, pattern) for pattern in generated):
            found.append(Diagnostic("unknown-file", f"/{path}", "is from no package, not in the profile and not reviewed"))
    for path in own:
        source, copy = overlay / path, root / path
        if not copy.is_symlink() and not copy.is_file():
            found.append(Diagnostic("missing-file", f"/{path}", "is in the profile, but not in the root"))
        elif source.is_symlink() != copy.is_symlink() or (
                source.readlink() != copy.readlink() if source.is_symlink() else
                source.read_bytes() != copy.read_bytes()):
            found.append(Diagnostic("changed-file", f"/{path}", "differs from the profile's copy"))
    return found


def review(image: Path, root: Path) -> list[Diagnostic]:
    """Everything that a finished root must agree with, from the documents in the repository's image directory."""
    policy = live_session.decode((image / "live-session.json").read_bytes())
    inputs = input_lock.decode((image / "inputs.lock.json").read_bytes())
    reviewed = decode((image / "root-files.json").read_bytes())
    overlay = image / "profile/airootfs"
    state = live_state.decode((image / "live-state.json").read_bytes())
    terminal = live_terminal.decode((image / "live-terminal.json").read_bytes())
    units = live_session.units_of(policy, root)
    return [*live_session.check(policy, root), *live_state.check_writers(state, *live_state.writers(units)),
            *live_state.check_log(state, root), *live_terminal.check_shell(terminal, root),
            *live_terminal.check_commands(terminal, root),
            *live_terminal.check_consoles(terminal, image / "profile", units), *check_packages(root, inputs),
            *check_files(root, overlay, reviewed["generated"]), *check_packaged(root, overlay, reviewed["changed"])]
