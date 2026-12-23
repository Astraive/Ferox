"""Why every path of a finished root is there, where its links lead, and whom it belongs to.

All of this works on an inventory of the root. Nothing here can follow a path into the computer that builds.
"""
from collections.abc import Iterable, Mapping
from fnmatch import fnmatchcase
import posixpath
import re

from .documents import Diagnostic, Refusal
from .native_root import Contributions

# The start mounts file systems at these directories, so what a link into them finds is made then.
AT_START = ("dev", "proc", "run", "sys", "tmp")
MAX_LINKS = 40  # as in the kernel
# An optional Ferox profile would leave one of these. The first image has none.
PROFILE_STATE = re.compile(r"(?:etc|usr/share|usr/lib|var/lib)/ferox/(?:profile|desktop)s?(?:/.*|\..*)?"
                           r"|(?:etc|usr/lib)/systemd/(?:system|user)/(?:.*/)?ferox-profile[^/]*")


def match(path: str, patterns: Iterable[str]) -> str | None:
    return next((pattern for pattern in patterns if fnmatchcase(path, pattern)), None)


def account(rows: Mapping[str, dict], contributed: Contributions, profile: Iterable[str], reviewed: Mapping[str, Mapping]
            ) -> tuple[dict[str, dict], list[Diagnostic]]:
    """Who put each path there: packages, the profile, or a step of the build that image/root-files.json names.

    A directory that nobody declares belongs to what it holds. What is left has no owner, and is refused by its path.
    """
    profile, ledger, found = set(profile), {}, []
    generated, replaced = reviewed["generated"], reviewed["replaced"]
    for path, row in rows.items():
        packages = sorted(contributed.get(path, ()))
        if PROFILE_STATE.fullmatch(path):
            found.append(Diagnostic("profile-state", f"/{path}", "belongs to an optional profile, and none is selected"))
        elif path in profile and packages and row["type"] != "directory":
            ledger[path] = {"by": "profile", "instead": packages, "why": replaced.get(path, "")}
            if path not in replaced:
                found.append(Diagnostic("implicit-replacement", f"/{path}", "the profile takes the place of a packaged file, and "
                                        "nobody reviewed that", subject=path, related=tuple(packages)))
        elif packages:
            ledger[path] = {"by": "packages", "names": packages}
        elif path in profile:
            ledger[path] = {"by": "profile"}
        elif pattern := match(path, generated):
            ledger[path] = {"by": "build", "producer": generated[pattern]["by"], "why": generated[pattern]["why"]}
    for path in sorted(rows, key=len, reverse=True):  # the deepest first
        parent = posixpath.dirname(path) or "."
        if path in ledger and path != "." and parent not in ledger and rows[parent]["type"] == "directory":
            ledger[parent] = {"by": "holds", "path": path}
    named = {item.path for item in found}
    found += [Diagnostic("unknown-path", f"/{path}", "is from no package, not in the profile and from no reviewed step of the "
                         "build", subject=path) for path in rows if path not in ledger and f"/{path}" not in named]
    found += [Diagnostic("unneeded-review", f"/{path}", "takes the place of no packaged file", subject=path)
              for path in replaced if not contributed.get(path) or path not in profile]
    return ledger, found


# --- Links ------------------------------------------------------------------------


def lead(rows: Mapping[str, dict], path: str) -> tuple[str, str]:
    """Where a link of the root ends, for a program inside it: ("found", path), ("at start", path) or ("absent", path)."""
    waiting, here, links = path.split("/")[::-1], "", 0
    while waiting:
        part = waiting.pop()
        if part in ("", "."):
            continue
        if part == "..":
            here = posixpath.dirname(here)
            continue
        following = f"{here}/{part}".lstrip("/")
        row = rows.get(following)
        if row is None:
            left = "/".join([following, *(item for item in waiting[::-1] if item)])
            return ("at start" if following.partition("/")[0] in AT_START else "absent"), left
        if row["type"] == "link":
            links += 1
            if links > MAX_LINKS:
                return "absent", following
            waiting += row["target"].split("/")[::-1]
            here = "" if row["target"].startswith("/") else here
        else:
            here = following
    return "found", here or "."


def check_links(rows: Mapping[str, dict], reviewed: Mapping[str, str]) -> tuple[dict[str, dict], list[Diagnostic]]:
    """The audit of every link. One that leads nowhere needs a review, by its own path."""
    audit, found, used = {}, [], set()
    for path, row in rows.items():
        if row["type"] != "link":
            continue
        state, target = lead(rows, path)
        audit[path] = {"target": row["target"], "leads": target, "state": state}
        if state != "absent":
            continue
        if pattern := match(path, reviewed):
            used.add(pattern)
            audit[path] |= {"state": "reviewed", "why": reviewed[pattern]}
        else:
            found.append(
                Diagnostic("unresolved-link", f"/{path}", f"the root has no /{target}", subject=path, related=(f"/{target}",)))
    found += [Diagnostic("unneeded-review", f"/{pattern}", "no link of this name leads nowhere", subject=pattern)
              for pattern in reviewed if pattern not in used]
    return audit, found


# --- Owners and attributes ------------------------------------------------------------


def accounts(table: str) -> dict[int, str]:
    """The numbers of the guest's /etc/passwd or /etc/group."""
    return {int(line.split(":")[2]): line.split(":")[0] for line in table.splitlines() if line}


def check_owners(rows: Mapping[str, dict], users: Mapping[int, str],
                 groups: Mapping[int, str]) -> tuple[dict[str, int], list[Diagnostic]]:
    """How many paths each owner has. A number that the guest has no name for is refused with its path."""
    counts: dict[str, int] = {}
    found = []
    for path, row in rows.items():
        for kind, number, known in (("user", row["owner"], users), ("group", row["group"], groups)):
            if number not in known:
                found.append(Diagnostic("unknown-owner", f"/{path}", f"belongs to {kind} {number}, which the guest does not have",
                                        subject=path, related=(f"{kind} {number}",)))
        name = f"{users.get(row['owner'], row['owner'])}:{groups.get(row['group'], row['group'])}"
        counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items())), found


def check_attributes(rows: Mapping[str, dict], reviewed: Mapping[str, Mapping[str, str]]) -> list[Diagnostic]:
    """Extended attributes give rights that no mode shows, so each one is reviewed with its value."""
    present = {path: row["attributes"] for path, row in rows.items() if "attributes" in row}
    return [
        Diagnostic("attribute-delta", f"/{path}", f"has {present.get(path, 'none')}, the review has {reviewed.get(path, 'none')}",
                   subject=path, related=tuple(sorted({*present.get(path, {}), *reviewed.get(path, {})})))
        for path in sorted(present.keys() | reviewed.keys()) if present.get(path) != reviewed.get(path)
    ]


def refuse_all(problems: Iterable[Diagnostic]) -> None:
    if problems := tuple(problems):
        raise Refusal(problems)
