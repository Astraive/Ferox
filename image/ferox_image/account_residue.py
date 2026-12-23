"""Look for what a setup leaves behind in a root that everybody gets: accounts, members and passwords that nobody approved.

The template is what the packages and the profile declare for systemd-sysusers, which made the accounts. A finding names
the file, the line and the kind of field. It never repeats what stands there, because that may be somebody's.
"""
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
import shlex

from .documents import Diagnostic

SYSUSERS = "usr/lib/sysusers.d"
LOCKED = ("!", "*")
# "x" says that the password is in the shadow file. An empty field in passwd means that nobody is asked for one.
ELSEWHERE = {"passwd": ("x",), "group": ("x",)}
# gshadow(5): with an empty field, only the members of a group get its rights. Arch's filesystem package has one, for root.
MEMBERS_ONLY = {"gshadow": ("root",)}
# Backups are written before the last change, so they hold no more than the files themselves.
USERS = ("passwd", "passwd-", "shadow", "shadow-")
GROUPS = ("group", "group-", "gshadow", "gshadow-")
FIELDS = {"passwd": ("name", "password", "number", "group", "description", "home", "shell"),
          "shadow": ("name", "password", "changed", "minimum", "maximum", "warning", "inactive", "expires", "reserved"),
          "group": ("name", "password", "number", "members"), "gshadow": ("name", "password", "administrators", "members")}
# These belong to one person or one computer, whatever they hold.
PERSONAL = ("etc/subuid", "etc/subgid", "root/.ssh", "home/*/.ssh", "root/.*_history", "home/*/.*_history", "root/.gnupg",
            "home/*/.gnupg", "var/lib/systemd/random-seed", "var/lib/systemd/credential.secret", "etc/ssh/ssh_host_*",
            "etc/NetworkManager/system-connections/*", "var/lib/AccountsService/users/*", "etc/machine-info", "var/lib/cloud",
            "etc/cloud")


@dataclass
class Template:
    users: set[str] = field(default_factory=set)
    groups: set[str] = field(default_factory=set)
    members: dict[str, set[str]] = field(default_factory=dict)
    descriptions: dict[str, str] = field(default_factory=dict)


def template(root: Path) -> Template:
    """What sysusers.d(5) files of the root ask for. The ledger shows that these files are the packages' own."""
    result = Template()
    for path in sorted((root / SYSUSERS).glob("*.conf")):
        for line in path.read_text(encoding="utf-8").splitlines():
            words = shlex.split(line, comments=True)
            if not words:
                continue
            kind, name = words[0][0], words[1]
            if kind == "u":
                result.users.add(name)
                result.groups.add(name)
                result.descriptions[name] = words[3] if len(words) > 3 and words[3] != "-" else ""
            elif kind == "g":
                result.groups.add(name)
            elif kind == "m":
                result.groups.add(words[2])
                result.members.setdefault(words[2], set()).add(name)
    return result


def lines(root: Path, name: str) -> Iterator[tuple[int, dict[str, str]]]:
    path = root / "etc" / name
    if path.is_file():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            yield number, dict(zip(FIELDS[name.rstrip("-")], line.split(":")))


def holds_something(path: Path) -> bool:
    return any(path.iterdir()) if path.is_dir() and not path.is_symlink() else path.is_symlink() or path.stat().st_size > 0


def check(root: Path) -> tuple[dict[str, int], list[Diagnostic]]:
    """The number of approved records in each account file, and everything that is not one."""
    approved, counts, found = template(root), {}, []

    def add(name: str, number: int, code: str, part: str, message: str) -> None:
        found.append(Diagnostic(code, f"/etc/{name}", message, subject=f"line {number}", related=(part,)))

    for name in (*USERS, *GROUPS):
        kind, seen = name.rstrip("-"), set()
        for number, row in lines(root, name):
            counts[name] = counts.get(name, 0) + 1
            if row["name"] in seen:  # programs take the first of them, and tools may change the other
                add(name, number, "repeated-record", "name", "an earlier line has the same name")
            seen.add(row["name"])
            if row["name"] not in (approved.users if name in USERS else approved.groups):
                add(name, number, "unapproved-record", "name", "no package or profile declares this record")
                continue
            secret = row["password"]
            if not secret:
                if row["name"] not in MEMBERS_ONLY.get(kind, ()):
                    add(name, number, "empty-password", "password", "is empty, which locks nothing")
            elif not secret.startswith(LOCKED) and secret not in ELSEWHERE.get(kind, ()):
                add(name, number, "usable-password", "password", "the field is not locked")
            elif secret.lstrip("!*x"):
                add(name, number, "password-leftover", "password", "is locked, but still holds something")
            if kind == "passwd" and row["description"] not in ("", approved.descriptions[row["name"]]):
                add(name, number, "changed-record", "description", "is not the declared one")
            members = {member for part in ("members", "administrators") for member in row.get(part, "").split(",") if member}
            if not members <= approved.members.get(row["name"], set()):
                add(name, number, "unapproved-member", "members", "holds a member that nobody declares")
    found += [
        Diagnostic("personal-data", f"/{path.relative_to(root).as_posix()}",
                   "belongs to one computer or person, and the image is for all") for pattern in PERSONAL
        for path in sorted(root.glob(pattern)) if holds_something(path)
    ]
    return counts, found
