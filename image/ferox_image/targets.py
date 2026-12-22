"""Which targets an image may be planned for, and what a planned row needs. See docs/architecture/image-targets.md.

Four different answers must never be confused: a name nobody declared, parts that do not belong together, a row
that a recorded decision leaves out, and an included row whose test firmware is not on this computer.
"""
from dataclasses import dataclass
from pathlib import Path
import re

from .documents import Diagnostic, Refusal, parse_json, pointer, refuse, sha256
from .lock import NAME, RELATIVE_PATH, Fields, Lock

KIND = "ferox-image-targets"
STATUSES = ("included", "excluded")


@dataclass(frozen=True)
class ArchitectureName:
    original: str  # as it was given
    resolved: str


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str
    record: str


@dataclass(frozen=True)
class Row:
    id: str
    architecture: str
    firmware: str
    loader: str
    decision: Decision
    packages: tuple[str, ...]  # image packages that the loader comes from
    files: tuple[str, ...]  # the loader's files in the profile
    fixtures: tuple[dict[str, str], ...]  # firmware sets for a virtual machine; the first complete one is used


@dataclass(frozen=True)
class Base:
    name: str
    package_format: str
    inventory: str  # where a root of this base keeps its package records


@dataclass(frozen=True)
class ForeignCode:
    """Files that are programs for another processor on purpose, such as firmware for a wireless card."""
    path: str
    reason: str


@dataclass(frozen=True)
class Policy:
    identity: str
    architectures: dict[str, str]  # every declared spelling, and the name it stands for
    base: Base
    rows: tuple[Row, ...]
    foreign_code: tuple[ForeignCode, ...]

    def architecture(self, name: str) -> ArchitectureName:
        """Only declared spellings count. Guessing that "x64" means x86_64 would widen the policy."""
        if name not in self.architectures:
            raise refuse("unknown-architecture", "/architecture",
                         f"{name!r} is not declared; known are {', '.join(self.architectures)}", subject=name)
        return ArchitectureName(name, self.architectures[name])


@dataclass(frozen=True)
class Request:
    architecture: str
    packages: str  # the architecture of the package layer
    firmware: str
    loader: str | None = None  # None: whatever the row declares


def decode(data: bytes) -> Policy:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "kind schemaVersion architectures base rows foreignCode")
    if top.value.get("kind") != KIND or top.value.get("schemaVersion") != 1:
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r}, version 1")
    names: dict[str, str] = {}
    for number, item in enumerate(top.items("architectures")):
        fields = Fields(found, item, ("architectures", number), "name aliases")
        name = fields.text("name", NAME)
        spellings = [name]
        for position, value in enumerate(fields.items("aliases")):
            alias = Fields(found, value, (*fields.path, "aliases", position), "name reason", subject=name)
            alias.text("reason")
            spellings.append(alias.text("name", NAME))
        for spelling in filter(None, spellings):
            if spelling in names:
                fields.wrong("duplicate-identity", None, f"{spelling} is declared twice", subject=spelling)
            names[spelling] = name
    base = Fields(found, top.value.get("base"), ("base",), "name packageFormat inventory")
    rows = tuple(read_row(found, item, number, names) for number, item in enumerate(top.items("rows")))
    for field in ("id", "firmware"):
        keys = [(row.architecture, getattr(row, field)) for row in rows]
        for number, key in enumerate(keys):
            if key in keys[:number]:
                top.wrong("duplicate-identity", "rows", f"two rows have the {field} {key[1]}", subject=rows[number].id)
    foreign = []
    for number, item in enumerate(top.items("foreignCode")):
        fields = Fields(found, item, ("foreignCode", number), "path reason")
        foreign.append(ForeignCode(fields.text("path", RELATIVE_PATH), fields.text("reason")))
    policy = Policy(sha256(data), names, Base(base.text("name", NAME), base.text("packageFormat", NAME),
                                              base.text("inventory", RELATIVE_PATH)), rows, tuple(foreign))
    if found:
        raise Refusal(found)
    return policy


def read_row(found: list[Diagnostic], value: object, number: int, names: dict[str, str]) -> Row:
    fields = Fields(found, value, ("rows", number), "id architecture firmware loader decision packages files fixtures")
    identity = fields.text("id", NAME)
    decision = Fields(found, fields.value.get("decision"), (*fields.path, "decision"), "status reason record",
                      subject=identity)
    row = Row(identity, fields.text("architecture", choices=tuple(dict.fromkeys(names.values()))),
              fields.text("firmware", NAME), fields.text("loader", NAME),
              Decision(decision.text("status", choices=STATUSES), decision.text("reason"),
                       decision.text("record", RELATIVE_PATH)),
              fields.names("packages"), fields.strings("files", RELATIVE_PATH),
              tuple(item if isinstance(item, dict) else {} for item in fields.items("fixtures")))
    for position, item in enumerate(row.fixtures):
        if not item or not all(isinstance(path, str) and re.fullmatch(RELATIVE_PATH, path) for path in item.values()):
            found.append(Diagnostic("invalid-value", pointer(*fields.path, "fixtures", position),
                                    "must name at least one file, each by a path without a leading slash",
                                    subject=identity))
    if row.decision.status == "included" and not (row.packages and row.fixtures):
        fields.wrong("missing-field", None, "an included row needs loader packages and a firmware fixture",
                     subject=identity)
    return row


def select(policy: Policy, request: Request) -> Row:
    """Find the row for a request. A refused request gets no row, also not a similar one."""
    architecture = policy.architecture(request.architecture).resolved
    if policy.architectures.get(request.packages) != architecture:
        raise refuse("mismatched-packages", "/packages",
                     f"the packages are for {request.packages}, but the target is {architecture}",
                     subject=request.packages)
    row = next((row for row in policy.rows if (row.architecture, row.firmware) == (architecture, request.firmware)),
               None)
    if row is None:
        raise refuse("unsupported-firmware", "/firmware", f"no row declares this firmware for {architecture}",
                     subject=request.firmware)
    if row.decision.status == "excluded":
        raise refuse("out-of-scope", "/firmware", row.decision.reason, subject=row.id, related=(row.decision.record,))
    if request.loader not in (None, row.loader):
        raise refuse("mismatched-loader", "/loader", f"{request.firmware} is started by {row.loader}",
                     subject=request.loader, related=(row.id,))
    return row


def plan(policy: Policy, requests: tuple[Request, ...], lock: Lock, profile: Path) -> dict:
    """The dry plan of an image: its rows and the loader inputs of each. Reads the lock and the profile only.

    It is complete or refused as a whole. Nothing is downloaded, unpacked or written.
    """
    rows = [(request, select(policy, request)) for request in requests]
    if not rows:
        raise refuse("missing-field", "/firmware", "no firmware was requested")
    present = {package.name: package for package in lock.packages if package.target == "image"}
    found, planned = [], []
    for request, row in rows:
        architecture = policy.architecture(request.architecture)
        if lock.architecture != architecture.resolved:
            found.append(Diagnostic("mismatched-packages", "/lock/architecture",
                                    f"the lock is for {lock.architecture}, but the target is {architecture.resolved}",
                                    subject=lock.architecture, related=(row.id,)))
            continue
        absent = [f"image:{name}" for name in row.packages if name not in present]
        absent += [f"profile:{name}" for name in row.files if not (profile / name).is_file()]
        found += [Diagnostic("missing-loader-input", "/inputs", "the row needs this input", subject=name,
                             related=(row.id,)) for name in absent]
        if not absent:
            planned.append({
                "row": row.id, "architecture": vars(architecture), "firmware": row.firmware, "loader": row.loader,
                "decision": vars(row.decision),
                "packages": {present[name].key: {"version": present[name].version, "digest": present[name].digest}
                             for name in row.packages},
                "files": {name: sha256((profile / name).read_bytes()) for name in row.files},
            })
    if found:
        raise Refusal(found)
    return {"kind": "ferox-image-plan", "policy": policy.identity, "lock": lock.identity, "rows": planned}


def profile_requests(profile: Path) -> tuple[Request, ...]:
    """What the archiso profile would build: one request for each of its boot modes."""
    definition = (profile / "profiledef.sh").read_text(encoding="utf-8")
    configuration = (profile / "pacman.conf").read_text(encoding="utf-8")
    architecture = re.search(r'^arch="([^"]+)"$', definition, re.MULTILINE)
    modes = re.search(r"^bootmodes=\(([^)]*)\)", definition, re.MULTILINE)
    packages = re.search(r"^Architecture = (\S+)$", configuration, re.MULTILINE)
    if not (architecture and modes and packages):
        raise refuse("missing-field", "/profile", "arch, bootmodes and pacman's Architecture must each be one value")
    pairs = [mode.strip("'\"").partition(".") for mode in modes[1].split()]
    return tuple(Request(architecture[1], packages[1], firmware, loader) for firmware, _, loader in pairs)


def firmware_fixture(row: Row, root: Path = Path("/")) -> dict:
    """The exact firmware a virtual machine test of this row would use on this computer.

    A missing file says something about the computer, never about the row's scope.
    """
    for paths in row.fixtures:
        if all((root / path).is_file() for path in paths.values()):
            return {"row": row.id, "decision": row.decision.status, "available": True,
                    "files": {role: {"path": path, "digest": sha256((root / path).read_bytes())}
                              for role, path in paths.items()}}
    raise refuse("fixture-unavailable", "/fixtures", "the row is included, but no complete firmware set for it is here",
                 subject=row.id, related=tuple(path for paths in row.fixtures for path in paths.values()))
