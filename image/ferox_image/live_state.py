"""Where a live session may write, who owns it and how long it lasts: image/live-state.json against a root or a guest."""
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import configparser
import re

from .documents import Diagnostic, Refusal, parse_json
from .lock import Fields
from .units import PROGRAM, RUNTIME, Units, suffix

RETENTIONS = ("read-only", "logout", "power-off")
UNIT_DIRECTORIES = {"StateDirectory": "/var/lib", "CacheDirectory": "/var/cache", "LogsDirectory": "/var/log",
                    "RuntimeDirectory": "/run", "ConfigurationDirectory": "/etc"}
TMPFILES = ("etc/tmpfiles.d", "usr/local/lib/tmpfiles.d", "usr/lib/tmpfiles.d")
CREATES = "fFwdDeqQvLcbpC"  # the tmpfiles.d(5) types that make, change or empty something
MAKES_DIRECTORY = "deqQv"  # those among them that at most add an empty directory; D and an age also empty it


@dataclass(frozen=True)
class Policy:
    paths: Mapping[str, Mapping[str, str]]
    log_path: str
    log_storage: str
    log_limit: str

    @property
    def log_limit_bytes(self) -> int:
        return int(self.log_limit[:-1]) * 1024 ** 2

    def place(self, path: str) -> str | None:
        """The nearest listed directory that holds a path."""
        parents = (path, *map(str, PurePosixPath(path).parents))
        return next((parent for parent in parents if parent in self.paths), None)


def decode(data: bytes) -> Policy:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion paths log")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    paths = top.value.get("paths")
    if not isinstance(paths, dict):
        top.wrong("wrong-type", "paths", "must be an object")
        paths = {}
    for path, entry in paths.items():
        fields = Fields(found, entry, ("paths", path), "owner retention holds", subject=path)
        fields.text("owner")
        fields.text("retention", choices=RETENTIONS)
        fields.text("holds")
        if not re.fullmatch(r"(/[A-Za-z0-9._-]+)+", path):
            fields.wrong("invalid-value", None, "must be an absolute path without a slash at the end")
    log = Fields(found, top.value.get("log"), ("log",), "path storage limit")
    policy = Policy(paths, log.text("path"), log.text("storage", choices=("volatile",)),
                    log.text("limit", pattern=r"[1-9][0-9]*M"))
    if found:
        raise Refusal(found)
    return policy


def check_writers(policy: Policy, writers: Mapping[str, str], directories: Mapping[str, str] = {}) -> list[Diagnostic]:
    """Every path that something writes needs a listed place, and none of them may be the medium itself.

    A path of `directories` is only made, not filled, so it may also be one that leads to a listed place, such as /var.
    """
    leading = {str(parent) for path in policy.paths for parent in PurePosixPath(path).parents}
    only_made = {path: writer for path, writer in directories.items() if path == "/" or path not in leading}
    found = []
    for path, writer in sorted((only_made | dict(writers)).items()):
        place = policy.place(path)
        if place is None:
            found.append(Diagnostic("unmapped-writer", path, f"{writer} writes where no owner and lifetime is recorded",
                                    subject=writer))
        elif policy.paths[place]["retention"] == "read-only":
            found.append(Diagnostic("writes-to-medium", path, f"{writer} writes into the read-only image", subject=writer))
    return found


def keeps(root: Path, path: str, settings: list[str]) -> bool:
    """Does a tmpfiles.d line leave a directory's mode, user and group as they are in the root? A new one changes nothing."""
    place = root / path.lstrip("/")
    if not place.is_dir():
        return True
    status, names = place.stat(), {}
    for name in ("passwd", "group"):
        table = root / "etc" / name
        rows = table.read_text(encoding="utf-8").splitlines() if table.is_file() else []
        names[name] = {"root": 0} | {row.split(":")[0]: int(row.split(":")[2]) for row in rows if row.count(":") > 2}
    mode, user, group = (value.strip('"') for value in (settings + ["-"] * 3)[:3])
    wanted = ((mode.lstrip("~"), lambda value: int(value, 8), status.st_mode & 0o7777),
              (user, lambda value: int(value) if value.isdigit() else names["passwd"].get(value), status.st_uid),
              (group, lambda value: int(value) if value.isdigit() else names["group"].get(value), status.st_gid))
    # A colon in front is for new directories only.
    return all(value == "-" or value.startswith(":") or number(value) == present for value, number, present in wanted)


def writers(units: Units) -> tuple[dict[str, str], dict[str, str]]:
    """What the units of a root and its tmpfiles.d lines say that they write, and the directories that they only make."""
    found: dict[str, str] = {}
    started = units.started("default.target")
    for name in {**started, **units.indirect(started)}:
        if name.startswith(PROGRAM) or suffix(name) in RUNTIME:
            continue
        unit = units.unit(name)
        for key, base in UNIT_DIRECTORIES.items():
            for directory in unit.words("Service", key):
                found.setdefault(f"{base}/{directory.split(':')[0]}", name)
        for path in unit.words("Service", "ReadWritePaths"):
            found.setdefault(path.lstrip("-+"), name)
    made: dict[str, str] = {}
    files: dict[str, Path] = {}
    for directory in reversed(TMPFILES):
        files |= {path.name: path for path in (units.root / directory).glob("*.conf")}
    for path in files.values():
        if path.is_symlink():  # to /dev/null, which switches the packaged file off
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            words = line.split()
            if len(words) > 1 and words[0][0] in CREATES:
                place = words[1].strip('"').rstrip("/") or "/"
                only_makes = (words[0][0] in MAKES_DIRECTORY and words[5:6] in ([], ["-"])
                              and keeps(units.root, place, words[2:5]))
                (made if only_makes else found).setdefault(place, f"tmpfiles.d/{path.name}")
    return found, made


def check_log(policy: Policy, root: Path) -> list[Diagnostic]:
    """journald has to keep the log in memory, up to the recorded limit."""
    settings: dict[str, str] = {}
    files = [root / "etc/systemd/journald.conf"]
    drop_ins: dict[str, Path] = {}
    for directory in ("usr/lib/systemd/journald.conf.d", "etc/systemd/journald.conf.d"):
        drop_ins |= {path.name: path for path in (root / directory).glob("*.conf")}
    for path in (*files, *(drop_ins[name] for name in sorted(drop_ins))):
        if path.is_file():
            config = configparser.ConfigParser(interpolation=None, strict=False)
            config.optionxform = str
            config.read_string(path.read_text(encoding="utf-8"))
            settings |= dict(config["Journal"]) if config.has_section("Journal") else {}
    wanted = {"Storage": policy.log_storage, "RuntimeMaxUse": policy.log_limit}
    return [Diagnostic("log-setting", "/etc/systemd/journald.conf.d", f"{key} is {settings.get(key)}, not {value}",
                       subject=key) for key, value in wanted.items() if settings.get(key) != value]


def check_layers(mounts: str) -> tuple[dict[str, dict], list[Diagnostic]]:
    """What the root of a live system is made of, from its /proc/mounts. The report proves the separation only when / is one overlay of
    a read-only SquashFS below and a memory file system for the changes, and each of the two is mounted once at its place."""
    rows = [(device, place, kind, frozenset(options.split(",")))
            for device, place, kind, options, *_ in (line.split() for line in mounts.splitlines() if line.strip())]

    def around(path: str) -> list[tuple]:
        """The mounts at the nearest place that holds this path."""
        places = [row[1] for row in rows if path == row[1] or path.startswith(row[1].rstrip("/") + "/")]
        return [row for row in rows if places and row[1] == max(places, key=len)]

    top = [row for row in rows if row[1] == "/"]
    if len(top) != 1 or top[0][2] != "overlay":
        return {}, [Diagnostic("no-layers", "/", f"the root is {', '.join(row[2] for row in top) or 'not in the report'}, not one overlay")]
    named = dict(option.split("=", 1) for option in top[0][3] if "=" in option)
    layers, found = {}, []
    for part, option, kind, mode in (("base", "lowerdir", "squashfs", "ro"), ("changes", "upperdir", "tmpfs", "rw")):
        path = named.get(option, "")
        below = around(path) if path.startswith("/") and ":" not in path else []
        if len(below) != 1 or below[0][1] == "/":
            found.append(Diagnostic("ambiguous-layer", f"/{part}", f"{option}={path} leads to {len(below)} mounts of its own, not to one",
                                    subject=part))
            continue
        _, place, seen, options = below[0]
        layers[part] = {"path": path, "place": place, "type": seen, "writable": "rw" in options}
        if seen != kind or mode not in options:
            found.append(Diagnostic("wrong-layer", f"/{part}", f"{place} is {seen}, {'writable' if 'rw' in options else 'read-only'}. It has "
                                    f"to be {kind}, {'writable' if mode == 'rw' else 'read-only'}", subject=part))
    return layers, found
