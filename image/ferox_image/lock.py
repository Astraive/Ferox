"""The build-input lock: which exact bytes may enter an image build. See docs/architecture/image-input-lock.md.

decode() turns the file into a Lock or raises a Refusal that names every rejected field. It never looks
anything up: a lock is a record of a finished resolution, not a request for one.
"""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date
import json
import re

from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, pointer, refuse, sha256

KIND = "ferox-image-inputs"
ARCHITECTURES = ("x86_64",)
TARGETS = ("build", "image")  # packages of the build system, and packages in the image
POLICIES = ("Required", "Required DatabaseOptional", "Required DatabaseRequired")  # each needs package signatures
DISPOSITIONS = ("unreviewed", "approved", "conditional", "reference-only", "excluded")
# Accepted algorithms and their hexadecimal length, by input class. Every digest is written "algorithm:hex".
DIGESTS = {
    "recipe": {"git-sha1": 40, "git-sha256": 64},
    "operation": {"sha256": 64},
    "index": {"sha256": 64},
    "artifact": {"sha256": 64},
    "package": {"sha256": 64},
}

NAME = r"[a-zA-Z0-9@_+][a-zA-Z0-9@._+-]*"
FILENAME = r"[a-zA-Z0-9@_+][a-zA-Z0-9@._+:~-]*"
VERSION = r"(?:[0-9]+:)?[^\s:/-]+-[0-9]+(?:\.[0-9]+)?"  # pacman's [epoch:]version-release
RELATIVE_PATH = r"(?!/)(?!(?:.*/)?\.{1,2}(?:/|$))[^\s\\]+"
# No query, fragment, escape or dot segment, so that the directories in the text are the ones that are read.
LOCATOR = r"https://[^\s/?#%\\]+(?:/(?!\.{1,2}(?:/|$))[^\s/?#%\\]+)+"
# The files that are not packages, by role, and the one form of version each may have.
ARTIFACTS = {"bootstrap": r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}"}


@dataclass(frozen=True)
class Index:
    repository: str
    locator: str
    digest: str


@dataclass(frozen=True)
class Snapshot:
    alias: str  # the date people use; the digests of the indexes are the identity
    indexes: tuple[Index, ...]  # in pacman's order of preference

    @property
    def identity(self) -> str:
        return sha256(canonical_bytes([[index.repository, index.digest] for index in self.indexes]))


@dataclass(frozen=True)
class Operation:
    id: str
    path: str
    digest: str


@dataclass(frozen=True)
class Recipe:
    revision: str
    operations: tuple[Operation, ...]  # in the order they run


@dataclass(frozen=True)
class Verification:
    policy: str  # pacman's SigLevel
    keyring: str  # the locked build package that holds the trusted keys


@dataclass(frozen=True)
class Signature:
    locator: str
    key: str


@dataclass(frozen=True)
class Artifact:
    role: str
    version: str
    locator: str
    digest: str
    signature: Signature
    redistribution: str
    review: str | None = None


@dataclass(frozen=True)
class Package:
    target: str
    repository: str
    name: str
    version: str
    architecture: str
    base: str  # the source package it was built from
    filename: str
    size: int
    digest: str
    licenses: tuple[str, ...]  # as the package declares them; not a review
    requires: tuple[str, ...]  # names of packages in the same target
    redistribution: str
    review: str | None = None

    @property
    def key(self) -> str:
        return f"{self.target}:{self.repository}/{self.name}"


@dataclass(frozen=True)
class Lock:
    architecture: str
    snapshot: Snapshot
    recipe: Recipe
    verification: Verification
    artifacts: tuple[Artifact, ...]
    requested: Mapping[str, tuple[str, ...]]  # what was asked for, by target
    packages: tuple[Package, ...]
    note: str | None = None  # for people; not part of the identity

    @property
    def identity(self) -> str:
        """The canonical digest of the plan: what goes in and what is done with it.

        The order of keys and of package rows, the note, and the addresses the bytes come from do not count.
        """
        def content(value):
            if isinstance(value, dict):
                return {key: content(item) for key, item in value.items() if key not in ("note", "locator")}
            return [content(item) for item in value] if isinstance(value, list) else value

        return sha256(canonical_bytes(content(document(self))))


MISSING = object()  # its absence was reported where the field was expected


class Fields:
    """Reads one JSON object and collects a diagnostic for each field that is missing, unknown or wrong.

    A getter returns an empty value for a refused field, so that one pass finds everything.
    """

    def __init__(self, found: list[Diagnostic], value: object, path: tuple, required: str, optional: str = "",
                 subject: str | None = None):
        self.found, self.path, self.subject = found, path, subject
        self.value = value if isinstance(value, dict) else {}
        if value is MISSING:
            return
        if not isinstance(value, dict):
            self.wrong("wrong-type", None, "must be an object")
            return
        for key in required.split():
            if key not in value:
                identity = key in ("snapshot", "indexes", "digest", "revision")
                self.wrong("missing-identity" if identity else "missing-field", key,
                           "there is no fixed identity to use" if identity else "the field is required")
        for key in sorted(value.keys() - {*required.split(), *optional.split()}):
            self.wrong("unknown-field", key, "the schema version does not define this field")

    def wrong(self, code: str, key: str | int | None, message: str, **details) -> None:
        path = self.path if key is None else (*self.path, key)
        self.found.append(Diagnostic(code, pointer(*path), message, **{"subject": self.subject, **details}))

    def text(self, key: str, pattern: str = r"\S(?:.*\S)?", choices: tuple[str, ...] = ()) -> str:
        value = self.value.get(key)
        if key not in self.value:
            return ""
        if not isinstance(value, str):
            self.wrong("wrong-type", key, "must be a quoted string; other JSON types lose the original spelling")
        elif choices and value not in choices:
            self.wrong("unknown-value", key, f"must be one of {', '.join(choices)}")
        elif not re.fullmatch(pattern, value):
            self.wrong("invalid-value", key, f"{value!r} is not well formed")
        else:
            return value
        return ""

    def optional_text(self, key: str) -> str | None:
        return self.text(key) if key in self.value else None

    def items(self, key: str) -> list:
        value = self.value.get(key, [])
        if not isinstance(value, list):
            self.wrong("wrong-type", key, "must be a list")
            return []
        return value

    def names(self, key: str) -> tuple[str, ...]:
        """A list of distinct package names whose order has no meaning."""
        names = self.strings(key, NAME)
        if len(set(names)) < len(names):
            self.wrong("duplicate-value", key, "a name is repeated")
        return tuple(sorted(names))

    def strings(self, key: str, pattern: str = r"\S(?:.*\S)?") -> tuple[str, ...]:
        values = self.items(key)
        for value in values:
            if not isinstance(value, str) or not re.fullmatch(pattern, value):
                self.wrong("invalid-value", key, f"{value!r} is not well formed")
                return ()
        return tuple(values)

    def digest(self, key: str, input_class: str) -> str:
        value = self.text(key)
        if not value:
            return ""
        algorithm, separator, digits = value.partition(":")
        accepted = DIGESTS[input_class]
        if not separator or algorithm not in accepted:
            self.wrong("unsupported-digest-algorithm", key, f"must be {' or '.join(accepted)}, a colon and the digest")
        elif len(digits) != accepted[algorithm]:
            self.wrong("wrong-digest-length", key, f"{algorithm} has {accepted[algorithm]} digits, not {len(digits)}")
        elif not re.fullmatch(r"[0-9a-f]+", digits):
            self.wrong("invalid-digest", key, "must be lowercase hexadecimal")
        else:
            return value
        return ""

    def locator(self, key: str, version: str) -> str:
        """An address with the fixed version as a directory. "latest" or a plain mirror path would move."""
        value = self.text(key, LOCATOR)
        if value and version and f"/{version}/" not in "/" + value.split("/", 3)[3]:
            self.wrong("moving-locator", key, f"the address has no directory {version}, so its content can move")
        return value

    def disposition(self) -> dict:
        status, review = self.text("redistribution", choices=DISPOSITIONS), self.optional_text("review")
        if status and (status == "unreviewed") != (review is None):
            self.wrong("unsupported-disposition", "redistribution",
                       "every status needs a review, except unreviewed, which cannot have one")
        return {"redistribution": status, "review": review}


def decode(data: bytes, decoders: Mapping[int, Callable[[dict], Lock]] | None = None) -> Lock:
    """Read the envelope, then hand the document to the one decoder that its schema version names."""
    decoders = DECODERS if decoders is None else decoders
    value = parse_json(data)
    if not isinstance(value, dict):
        raise refuse("wrong-type", "/", "must be an object")
    if value.get("kind") != KIND:
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r}")
    version = value.get("schemaVersion")
    if type(version) is not int or version not in decoders:  # True == 1 in Python
        raise refuse("unsupported-schema-version", "/schemaVersion",
                     f"{version!r} is not supported; this reader knows {', '.join(map(str, decoders))}")
    return decoders[version](value)


def decode_v1(value: dict) -> Lock:
    found: list[Diagnostic] = []
    top = Fields(found, value, (), "kind schemaVersion architecture snapshot recipe verification artifacts requested "
                 "packages", "note")
    architecture = top.text("architecture")
    if architecture and architecture not in ARCHITECTURES:
        top.wrong("unsupported-architecture", "architecture", f"{architecture} is not a supported target",
                  subject=architecture)
        architecture = ""
    snapshot = read_snapshot(found, value.get("snapshot", MISSING))
    repositories = {index.repository for index in snapshot.indexes}
    lock = Lock(
        architecture=architecture,
        snapshot=snapshot,
        recipe=read_recipe(found, value.get("recipe", MISSING)),
        verification=read_verification(found, value.get("verification", MISSING)),
        artifacts=tuple(read_artifact(found, item, ("artifacts", number))
                        for number, item in enumerate(top.items("artifacts"))),
        requested=read_requested(found, value.get("requested", MISSING)),
        packages=tuple(read_package(found, item, number, architecture, repositories)
                       for number, item in enumerate(top.items("packages"))),
        note=top.optional_text("note"),
    )
    for name, missing in (("packages", "a lock without packages locks nothing"),
                          ("artifacts", "without the bootstrap system there is nothing to build in")):
        if value.get(name) == []:
            top.wrong("missing-field", name, missing)
    check_unique(found, "artifacts", [(artifact.role, artifact.digest) for artifact in lock.artifacts])
    check_unique(found, "packages", [(package.key if package.target and package.repository and package.name else "",
                                      package.digest) for package in lock.packages])
    if not found:
        check_names(found, lock)
    if not found:
        check_references(found, lock)
    if found:
        raise Refusal(found)
    return replace(lock, artifacts=tuple(sorted(lock.artifacts, key=lambda artifact: artifact.role)),
                   packages=tuple(sorted(lock.packages, key=lambda package: package.key)))


DECODERS: Mapping[int, Callable[[dict], Lock]] = {1: decode_v1}


def read_snapshot(found: list[Diagnostic], value: object) -> Snapshot:
    fields = Fields(found, value, ("snapshot",), "alias indexes")
    alias = fields.text("alias", r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
    try:
        date.fromisoformat(alias or "2026-01-01")
    except ValueError:
        fields.wrong("invalid-value", "alias", f"{alias} is not a date")
    indexes = []
    for number, item in enumerate(fields.items("indexes")):
        name = item.get("repository") if isinstance(item, dict) else None
        index = Fields(found, item, ("snapshot", "indexes", number), "repository locator digest",
                       subject=f"index:{name}")
        # The Arch archive writes the date as directories.
        indexes.append(Index(index.text("repository", NAME), index.locator("locator", alias.replace("-", "/")),
                             index.digest("digest", "index")))
    if "indexes" in fields.value and not indexes:
        fields.wrong("missing-identity", "indexes", "an alias alone does not fix the content of a snapshot")
    check_unique(found, "snapshot/indexes", [(index.repository, index.digest) for index in indexes])
    return Snapshot(alias, tuple(indexes))


def read_recipe(found: list[Diagnostic], value: object) -> Recipe:
    fields = Fields(found, value, ("recipe",), "revision operations")
    operations = []
    for number, item in enumerate(fields.items("operations")):
        name = item.get("id") if isinstance(item, dict) else None
        operation = Fields(found, item, ("recipe", "operations", number), "id path digest",
                           subject=f"operation:{name}")
        operations.append(Operation(operation.text("id", NAME), operation.text("path", RELATIVE_PATH),
                                    operation.digest("digest", "operation")))
    if fields.value.get("operations") == []:
        fields.wrong("missing-field", "operations", "a recipe without operations builds nothing")
    check_unique(found, "recipe/operations", [(operation.id, operation.digest) for operation in operations])
    return Recipe(fields.digest("revision", "recipe"), tuple(operations))


def read_verification(found: list[Diagnostic], value: object) -> Verification:
    fields = Fields(found, value, ("verification",), "policy keyring")
    return Verification(fields.text("policy", choices=POLICIES), fields.text("keyring", NAME))


def read_artifact(found: list[Diagnostic], value: object, path: tuple) -> Artifact:
    name = value.get("role") if isinstance(value, dict) else None
    fields = Fields(found, value, path, "role version locator digest signature redistribution", "review",
                    subject=f"artifact:{name}")
    role = fields.text("role", choices=tuple(ARTIFACTS))
    version = fields.text("version", ARTIFACTS[role]) if role else ""
    proof = Fields(found, fields.value.get("signature", MISSING), (*fields.path, "signature"), "locator key",
                   subject=fields.subject)
    signature = Signature(proof.locator("locator", version), proof.text("key", r"[0-9A-F]{40}"))
    return Artifact(role, version, fields.locator("locator", version),
                    fields.digest("digest", "artifact"), signature, **fields.disposition())


def read_requested(found: list[Diagnostic], value: object) -> dict[str, tuple[str, ...]]:
    fields = Fields(found, value, ("requested",), " ".join(TARGETS))
    for target in TARGETS:
        if fields.value.get(target) == []:
            fields.wrong("missing-field", target, "a target without requests needs nothing")
    return {target: fields.names(target) for target in TARGETS}


def read_package(found: list[Diagnostic], value: object, number: int, architecture: str,
                 repositories: set[str]) -> Package:
    raw = value if isinstance(value, dict) else {}
    fields = Fields(found, value, ("packages", number), "target repository name version architecture base filename "
                    "size digest licenses requires redistribution", "review",
                    subject=f"{raw.get('target')}:{raw.get('repository')}/{raw.get('name')}")
    size = fields.value.get("size", 1)
    if type(size) is not int or size < 1:
        fields.wrong("wrong-type", "size", "must be a positive whole number of bytes")
        size = 0
    package = Package(
        target=fields.text("target", choices=TARGETS), repository=fields.text("repository", NAME),
        name=fields.text("name", NAME), version=fields.text("version", VERSION),
        architecture=fields.text("architecture"), base=fields.text("base", NAME),
        filename=fields.text("filename", FILENAME), size=size,
        digest=fields.digest("digest", "package"), licenses=fields.strings("licenses"),
        requires=fields.names("requires"), **fields.disposition())
    if package.repository and repositories and package.repository not in repositories:
        fields.wrong("unknown-repository", "repository", "the snapshot has no index for this repository")
    if architecture and package.architecture and package.architecture not in (architecture, "any"):
        fields.wrong("conflicting-architecture", "architecture",
                     f"{package.architecture} does not run on the target {architecture}")
    return package


def check_unique(found: list[Diagnostic], path: str, records: list[tuple[str, str]]) -> None:
    """Report a repeated key with both records; neither of them wins."""
    first: dict[str, int] = {}
    for number, (key, digest) in enumerate(records):
        original = first.setdefault(key, number)
        if key and original != number:
            which = "the same" if records[original][1] == digest else "another"
            found.append(Diagnostic("duplicate-identity", f"/{path}/{number}", f"repeats a record with {which} digest",
                                    subject=key, related=(f"/{path}/{original}",)))


def check_names(found: list[Diagnostic], lock: Lock) -> None:
    """Repositories and targets may share a name, but one system can only hold one package of a name."""
    first: dict[tuple[str, str], int] = {}
    for number, package in enumerate(lock.packages):
        original = first.setdefault((package.target, package.name), number)
        if original != number:
            found.append(Diagnostic("conflicting-name", pointer("packages", number),
                                    f"the {package.target} cannot hold two packages named {package.name}",
                                    subject=package.key, related=(lock.packages[original].key,)))


def check_references(found: list[Diagnostic], lock: Lock) -> None:
    """Every requested or required name must be a locked package of the same target, and every package needed."""
    present = {(package.target, package.name) for package in lock.packages}
    wanted: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for target, names in lock.requested.items():
        for name in names:
            wanted.setdefault((target, name), []).append(("requested", pointer("requested", target)))
    wanted.setdefault(("build", lock.verification.keyring), []).append(("verification", "/verification/keyring"))
    for number, package in enumerate(lock.packages):
        for name in package.requires:
            wanted.setdefault((package.target, name), []).append((package.key, pointer("packages", number, "requires")))
    for (target, name), users in sorted(wanted.items()):
        if (target, name) not in present:
            found.append(Diagnostic("missing-package", users[0][1], "a needed package is not in the lock",
                                    subject=f"{target}:{name}", related=tuple(sorted({user for user, _ in users}))))
    if not found:
        needed = {package.key for target in TARGETS for package in closure(lock, target)}
        found += [Diagnostic("unneeded-package", pointer("packages", number), "nothing in the lock asks for it",
                             subject=package.key)
                  for number, package in enumerate(lock.packages) if package.key not in needed]


def closure(lock: Lock, target: str) -> tuple[Package, ...]:
    """The requested packages of one target and everything they need, each once."""
    present = {package.name: package for package in lock.packages if package.target == target}
    reached: set[str] = set()
    waiting = list(lock.requested[target])
    while waiting:
        name = waiting.pop()
        if name not in reached:
            reached.add(name)
            waiting.extend(present[name].requires)
    return tuple(package for name, package in sorted(present.items()) if name in reached)


def dependents(lock: Lock, packages: Iterable[Package]) -> set[str]:
    """The keys of all packages that need one of these, directly or through others. Without the given ones."""
    reached, waiting = {package.key for package in packages}, list(packages)
    given = set(reached)
    while waiting:
        needed = waiting.pop()
        for user in lock.packages:
            if user.target == needed.target and needed.name in user.requires and user.key not in reached:
                reached.add(user.key)
                waiting.append(user)
    return reached - given


def document(lock: Lock) -> dict:
    """The lock as plain JSON data, without the fields that are absent."""
    def plain(value):
        if isinstance(value, dict):
            return {key: plain(item) for key, item in value.items() if item is not None}
        return [plain(item) for item in value] if isinstance(value, (list, tuple)) else value

    note = {"note": lock.note} if lock.note else {}
    return {"kind": KIND, "schemaVersion": 1, **note, **plain(asdict(replace(lock, note=None)))}


def serialize(lock: Lock) -> bytes:
    """Write the file: one line per package, so that a change of one package is a change of one line."""
    value = document(lock)
    rows = [json.dumps(package, ensure_ascii=False) for package in value.pop("packages")]
    head = json.dumps(value, ensure_ascii=False, indent=2).removesuffix("\n}")
    return (head + ',\n  "packages": [\n    ' + ",\n    ".join(rows) + "\n  ]\n}\n").encode("utf-8")


@dataclass(frozen=True)
class Reconciliation:
    """What a changed lock means for work that was done with the reviewed one."""
    reviewed: str
    proposed: str
    changes: tuple[str, ...]

    @property
    def state(self) -> str:
        # A receipt names the identity it was made for, so it holds exactly as long as the identity does.
        return "reviewed" if self.reviewed == self.proposed else "pending-reconciliation"


def reconcile(reviewed: Lock, proposed: Lock) -> Reconciliation:
    before, after = facts(reviewed), facts(proposed)
    changes = tuple(f"{path}: {before.get(path, 'absent')} -> {after.get(path, 'absent')}"
                    for path in sorted(before.keys() | after.keys()) if before.get(path) != after.get(path))
    return Reconciliation(reviewed.identity, proposed.identity, changes)


def facts(lock: Lock) -> dict[str, str]:
    """Every value under a path that stays the same when rows move."""
    result = {}

    def visit(path: str, value: object) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                visit(f"{path}/{key}", item)
        else:
            result[path] = value if isinstance(value, str) else canonical_bytes(value).decode()

    value = document(replace(lock, note=None))
    value["packages"] = {package.key: row for package, row in zip(lock.packages, value["packages"], strict=True)}
    value["artifacts"] = {row["role"]: row for row in value["artifacts"]}
    visit("", value)
    return result
