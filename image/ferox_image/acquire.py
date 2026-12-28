"""Bring the exact objects that a lock names into a local store. See docs/architecture/image-input-admission.md.

A mirror, a preload directory or an interrupted transfer can only decide where bytes come from, never which
bytes. What was tried is reported beside the plan and does not change it. A complete object is not yet a trusted
one: verify.py decides that.
"""
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
import fcntl
import hashlib
import json
import os
import re
import shutil
import tarfile
import time
import urllib.request

from .documents import Diagnostic, pointer, refuse
from .lock import Lock, dependents
from .resolve import read_indexes

BLOCK = 1 << 20
TRANSIENT = ("unreachable", "interrupted")  # worth another try at the same source
# The most bytes that are read of an object whose size the lock does not give. Far above what Arch has.
LARGEST = {"signature": 1 << 14, "index": 1 << 27, "artifact": 1 << 30}


@dataclass(frozen=True)
class Object:
    """One file to bring in. The digest is its identity; only a detached signature has none of its own."""
    kind: str  # index, artifact, signature or package
    users: tuple[str, ...]  # keys of the locked records that need it
    digest: str | None
    filename: str
    locator: str
    path: str  # of the first user in the lock
    size: int | None = None
    entry: str | None = None  # the entry of the pinned index that lists it

    @property
    def largest(self) -> int:
        return self.size or LARGEST[self.kind]


@dataclass(frozen=True)
class Attempt:
    source: str  # "store", or the address or directory that was asked
    outcome: str  # complete, not-found, refused, unreachable, interrupted or content-mismatch
    detail: str
    expected: int | None = None  # bytes, as the source announced them
    received: int | None = None
    resumed: int = 0  # bytes reused from an earlier transfer
    discarded: int = 0  # bytes of an earlier transfer that were not reused


@dataclass(frozen=True)
class Result:
    object: Object
    path: Path | None  # only a complete object has one
    attempts: tuple[Attempt, ...]


@dataclass(frozen=True)
class Policy:
    attempts: int = 3  # per source
    pause: float = 2  # seconds before the second try, growing by the same amount
    timeout: float = 30  # seconds without any byte
    limit: float = 1800  # seconds for one transfer
    workers: int = 4


@dataclass(frozen=True)
class Sources:
    """Where to look, in this order: the store, the preload directories, then the mirrors."""
    mirrors: tuple[str, ...] | None = None  # None: the addresses in the lock; (): no network
    preload: tuple[Path, ...] = ()

    def addresses(self, locator: str) -> tuple[str, ...]:
        if self.mirrors is None:
            return (locator,)
        return tuple(mirror.rstrip("/") + urlsplit(locator).path for mirror in self.mirrors)


@dataclass(frozen=True)
class Acquisition:
    lock: Lock
    objects: tuple[Object, ...]
    results: tuple[Result, ...]
    selections: tuple[dict, ...]
    unresolved: tuple[Diagnostic, ...]

    def report(self) -> dict:
        planned = {result.object for result in self.results} == set(self.objects)
        return {
            "kind": "ferox-input-acquisition",
            "schemaVersion": 1,
            "lock": self.lock.identity,
            "snapshot": {"alias": self.lock.snapshot.alias, "identity": self.lock.snapshot.identity},
            "state": "unresolved" if self.unresolved else "complete",
            # Without its catalogs there is no plan, and nothing else was looked for.
            "plan": {"objects": [{key: value for key, value in asdict(item).items() if key != "path"}
                                 for item in self.objects],
                     "selections": list(self.selections)} if planned else None,
            "observations": [{"users": result.object.users, "digest": result.object.digest,
                              "state": "complete" if result.path else "unresolved",
                              "attempts": [asdict(attempt) for attempt in result.attempts]}
                             for result in self.results],
            "unresolved": [asdict(item) for item in self.unresolved],
        }


def origins(report: Mapping) -> dict:
    """How many objects of an acquisition were whole in the store from an earlier run, and how many had to be fetched."""
    found = [row["attempts"][0]["source"] == "store" and row["attempts"][0]["outcome"] == "complete" for row in report["observations"]]
    return {"fromStore": sum(found), "fetched": len(found) - sum(found),
            "start": "cold" if not any(found) else "warm" if all(found) else "partly warm"}


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()


def is_signature(data: bytes) -> bool:
    """One binary OpenPGP signature packet and nothing else (RFC 9580, section 4.2). It says nothing about whose."""
    size = {0x88: 1, 0x89: 2, 0x8a: 4, 0xc2: 1}.get(data[0] if data else 0)
    if size is None or len(data) <= size:
        return False
    length, start = int.from_bytes(data[1:1 + size]), 1 + size
    if data[0] == 0xc2 and length >= 192:  # the newer packets have longer lengths in two bytes, or five
        length, start = ((length - 192 << 8) + data[2] + 192, 3) if length < 224 else (int.from_bytes(data[2:6]), 6)
    return len(data) == start + length


class SecureRedirects(urllib.request.HTTPRedirectHandler):
    """Do not leave TLS. The digest protects everything but a signature, which has none."""

    def redirect_request(self, request, stream, code, message, headers, address):
        if request.type == "https" and urlsplit(address).scheme != "https":
            raise HTTPError(request.full_url, code, "leads to an address without TLS", headers, stream)
        return super().redirect_request(request, stream, code, message, headers, address)


OPENER = urllib.request.build_opener(SecureRedirects)


def origin_of(note: Path) -> dict[str, str]:
    """The source and revision of partial bytes. A damaged note is like none: the transfer starts again."""
    try:
        value = json.loads(note.read_bytes())
        return value if all(value[name].isascii() and value[name].isprintable()
                            for name in ("address", "revision")) else {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def everything_below(directory: Path) -> list[Path]:
    """All files, links and directories. One that cannot be read is an error; leaving it out would hide its files."""
    def fail(error: OSError):
        raise error

    return [Path(place, name) for place, directories, files in os.walk(directory, onerror=fail)
            for name in (*directories, *files)]


def object_name(item: Object) -> str:
    """The key of an object in the store: its content. Only the classes of a lock have one, so nothing that a build
    made can be kept there or asked for."""
    if item.kind not in LARGEST and item.kind != "package":
        raise refuse("ineligible-class", item.path, f"{item.kind} is no class of locked inputs: {item.filename}",
                     subject=item.users[0])
    if item.digest:
        return item.digest.partition(":")[2]
    return hashlib.sha256(item.locator.encode()).hexdigest() + ".sig"


class Store:
    """Complete objects by digest. Parts of objects stay in a directory of their own until they are whole."""

    def __init__(self, root: Path):
        self.objects, self.partial, self.locks = (root / name for name in ("objects", "partial", "locks"))
        for directory in (self.objects, self.partial, self.locks):
            directory.mkdir(parents=True, exist_ok=True)

    def path(self, item: Object) -> Path:
        return self.objects / object_name(item)

    @contextmanager
    def reserved(self, item: Object, waiting: Callable[[], None]):
        """One reader brings an object in; others wait for it. The kernel frees the lock if that reader dies."""
        with (self.locks / object_name(item)).open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                waiting()
                fcntl.flock(lock, fcntl.LOCK_EX)
            yield


class Reader:
    def __init__(self, store: Store, sources: Sources, policy: Policy, tell: Callable[[str], None],
                 sleep: Callable[[float], None] = time.sleep):
        self.store, self.sources, self.policy, self.tell, self.sleep = store, sources, policy, tell, sleep
        self.stopped = False  # set when the program is told to end, so that threads do not finish long transfers

    def read(self, item: Object) -> Result:
        with self.store.reserved(item, lambda: self.tell(f"waiting for another reader of {item.filename}")):
            attempts = []
            for attempt in self.attempts(item):
                attempts.append(attempt)
                self.tell(f"{attempt.outcome}: {item.filename} from {attempt.source}")
                if attempt.outcome == "complete":
                    return Result(item, self.store.path(item), tuple(attempts))
            return Result(item, None, tuple(attempts))

    def attempts(self, item: Object) -> Iterable[Attempt]:
        """Try each source until one completes the object. The caller stops there."""
        stored = self.store.path(item)
        if stored.is_file():
            yield self.settle(item, stored, "store")
        for directory in self.sources.preload:
            file = directory / item.filename
            if not file.is_file():
                yield Attempt(str(directory), "not-found", f"has no {item.filename}")
                continue
            copy = self.store.partial / f"{object_name(item)}.copy"
            shutil.copyfile(file, copy)
            yield self.settle(item, copy, str(directory))
        for address in self.sources.addresses(item.locator):
            for number in range(1, self.policy.attempts + 1):
                attempt = self.transfer(item, address)
                yield attempt
                # A bad object that began with reused bytes says nothing about what the source has.
                if attempt.outcome not in TRANSIENT and not attempt.resumed:
                    break
                if number < self.policy.attempts:
                    self.sleep(self.policy.pause * number)

    def settle(self, item: Object, file: Path, source: str, **counts) -> Attempt:
        """Move a whole file into the complete set, or drop it when it is not the locked object."""
        found = file_digest(file)
        if item.digest not in (None, found):
            file.unlink()
            return Attempt(source, "content-mismatch", f"has {found}", **counts)
        if item.kind == "signature" and not is_signature(file.read_bytes()):
            file.unlink()
            return Attempt(source, "content-mismatch", "has something that is no signature", **counts)
        os.replace(file, self.store.path(item))
        return Attempt(source, "complete", found, **counts)

    def transfer(self, item: Object, address: str) -> Attempt:
        part = self.store.partial / object_name(item)
        note = part.with_name(part.name + ".json")  # which source and revision the partial bytes belong to
        kept = part.stat().st_size if part.is_file() else 0
        origin = origin_of(note) if kept else {}
        headers = {"Accept-Encoding": "identity", "User-Agent": "ferox-image-inputs"}
        if origin.get("address") == address:
            headers |= {"Range": f"bytes={kept}-", "If-Range": origin["revision"]}
        end = time.monotonic() + self.policy.limit
        try:
            with OPENER.open(urllib.request.Request(address, headers=headers),
                             timeout=self.policy.timeout) as response:
                span = re.fullmatch(r"bytes (\d+)-\d+/(\d+)", response.headers.get("Content-Range", ""))
                resumed = kept if response.status == 206 else 0
                if resumed and (not span or int(span[1]) != kept):
                    part.unlink()
                    return Attempt(address, "interrupted", "sent another range than the requested one",
                                   discarded=kept)
                length = span[2] if resumed else response.headers.get("Content-Length")
                expected = int(length) if length else None
                counts = {"expected": expected, "resumed": resumed, "discarded": kept - resumed}
                if None not in (expected, item.size) and expected != item.size:
                    part.unlink(missing_ok=True)
                    return Attempt(address, "content-mismatch",
                                   f"offers {expected} bytes; the locked object has {item.size}", **counts)
                if not resumed:
                    part.write_bytes(b"")
                    note.unlink(missing_ok=True)
                    revision = response.headers.get("ETag", "")
                    if revision.startswith('"'):  # a weak one does not promise equal bytes
                        note.write_text(json.dumps({"address": address, "revision": revision}))
                received, problem = self.copy(response, part, resumed, end, item.largest)
        except HTTPError as error:
            error.close()
            if error.code == 416:  # nothing is left after the partial bytes, yet they were not the object
                part.unlink(missing_ok=True)
                return Attempt(address, "interrupted", "has no such range", discarded=kept)
            outcome = ("not-found" if error.code in (404, 410) else
                       "unreachable" if error.code in (408, 429) or error.code >= 500 else "refused")
            return Attempt(address, outcome, f"HTTP {error.code}" + (
                f", {error.reason}" if error.code < 400 else ""))
        except (OSError, HTTPException, ValueError) as error:  # a ValueError is a malformed length or address
            return Attempt(address, "unreachable", str(getattr(error, "reason", error)) or type(error).__name__)
        if received > item.largest:
            part.unlink()
            note.unlink(missing_ok=True)
            return Attempt(address, "content-mismatch", f"sends more than {item.largest} bytes", received=received,
                           **counts)
        if problem or (expected is not None and received != expected):
            return Attempt(address, "interrupted", problem or "ended early", received=received, **counts)
        note.unlink(missing_ok=True)
        return self.settle(item, part, address, received=received, **counts)

    def copy(self, response, part: Path, received: int, end: float, largest: int) -> tuple[int, str]:
        with part.open("ab", buffering=0) as output:
            try:
                # One byte more than the most shows that there is too much.
                while block := response.read1(min(BLOCK, largest + 1 - received)):
                    output.write(block)
                    received += len(block)
                    if self.stopped:
                        raise KeyboardInterrupt
                    if time.monotonic() > end:
                        return received, "took too long"
            except (OSError, HTTPException) as error:
                return received, str(error) or type(error).__name__
        return received, ""


def objects_of(lock: Lock) -> tuple[Object, ...]:
    """Every file that the lock names, each once. A package file can serve the build system and the image."""
    objects = [Object("index", (f"index:{index.repository}",), index.digest, index.locator.rpartition("/")[2],
                      index.locator, pointer("snapshot", "indexes", number))
               for number, index in enumerate(lock.snapshot.indexes)]
    for number, artifact in enumerate(lock.artifacts):
        for kind, digest, locator in (("artifact", artifact.digest, artifact.locator),
                                      ("signature", None, artifact.signature.locator)):
            objects.append(Object(kind, (f"{kind}:{artifact.role}",), digest, locator.rpartition("/")[2], locator,
                                  pointer("artifacts", number)))
    directories = {index.repository: index.locator.rpartition("/")[0] for index in lock.snapshot.indexes}
    packages: dict[str, Object] = {}
    names: dict[str, str] = {}
    for number, package in enumerate(lock.packages):
        if names.setdefault(package.filename, package.digest) != package.digest:
            raise refuse("conflicting-filename", pointer("packages", number, "filename"),
                         "another locked package has other bytes under this name", subject=package.key)
        if known := packages.get(package.digest):
            packages[package.digest] = replace(known, users=(*known.users, package.key))
        else:
            packages[package.digest] = Object(
                "package", (package.key,), package.digest, package.filename,
                f"{directories[package.repository]}/{quote(package.filename)}", pointer("packages", number),
                package.size, f"{package.repository}: {package.name}-{package.version}")
    return (*objects, *packages.values())


def capability(need: str) -> str:
    return re.split("[<>=]", need)[0]


def check_catalog(lock: Lock, indexes: Mapping[str, Mapping[str, dict]]) -> tuple[list[dict], list[Diagnostic]]:
    """Find each locked package and each locked provider in the pinned indexes. Nothing else may take their place."""
    selections, found = [], []
    offers: dict[str, list[str]] = {}
    for repository, entries in indexes.items():
        for name, fields in entries.items():
            for offered in sorted({name, *map(capability, fields.get("%PROVIDES%", []))}):
                offers.setdefault(offered, []).append(f"{repository}/{name}")
    origins = {(package.target, package.name): f"{package.repository}/{package.name}" for package in lock.packages}
    for number, package in enumerate(lock.packages):
        fields = indexes[package.repository].get(package.name)
        if fields is None:
            found.append(Diagnostic("no-candidate", pointer("packages", number), "the pinned index has no such package",
                                    subject=package.key))
            continue
        listed = {"version": fields["%VERSION%"][0], "architecture": fields["%ARCH%"][0],
                  "filename": fields["%FILENAME%"][0], "size": int(fields["%CSIZE%"][0]),
                  "digest": f"sha256:{fields['%SHA256SUM%'][0]}"}
        found += [Diagnostic("catalog-mismatch", pointer("packages", number, name),
                             f"the pinned index has {value}", subject=package.key)
                  for name, value in listed.items() if getattr(package, name) != value]
        locked = [origins[package.target, name] for name in package.requires]
        for need in fields.get("%DEPENDS%", []):
            candidates = offers.get(capability(need), [])
            chosen = next((origin for origin in locked if origin in candidates), None)
            others = tuple(sorted(origin for origin in candidates if origin != chosen))
            if chosen is None:
                found.append(Diagnostic("unresolved-provider", pointer("packages", number, "requires"),
                                        f"the pinned index has no locked provider of {need}; others are not used",
                                        subject=package.key, related=others))
            elif others:
                selections.append({"consumer": package.key, "need": need, "provider": chosen, "notUsed": others})
    return selections, found


def missing(lock: Lock, result: Result) -> Diagnostic:
    item = result.object
    outcomes = [attempt.outcome for attempt in result.attempts]
    if item.kind == "index":
        # A source that answers with other bytes has moved on. That is not the same as no answer.
        code = "unavailable-revision" if "content-mismatch" in outcomes else "unavailable-catalog"
    else:
        code = "content-mismatch" if "content-mismatch" in outcomes else "unavailable-object"
    tried = "; ".join(f"{attempt.source}: {attempt.outcome}, {attempt.detail}" for attempt in result.attempts)
    needed = dependents(lock, [package for package in lock.packages if package.key in item.users])
    return Diagnostic(code, item.path, f"{item.filename} {item.digest or ''}: {tried or 'there is no source to ask'}",
                      subject=item.users[0], related=tuple(sorted({*item.users[1:], *needed})))


def acquire(lock: Lock, store: Store, sources: Sources, policy: Policy = Policy(),
            tell: Callable[[str], None] = lambda message: None,
            sleep: Callable[[float], None] = time.sleep) -> Acquisition:
    """Look up the catalogs first, then every object they list. All that is missing is reported at once."""
    objects = objects_of(lock)
    reader = Reader(store, sources, policy, tell, sleep)
    catalogs = [reader.read(item) for item in objects if item.kind == "index"]
    unresolved = [missing(lock, result) for result in catalogs if not result.path]
    selections = []
    if not unresolved:
        contents = {index.repository: result.path.read_bytes()
                    for index, result in zip(lock.snapshot.indexes, catalogs, strict=True)}
        try:
            selections, unresolved = check_catalog(lock, read_indexes(lock.snapshot, contents))
        except (tarfile.TarError, KeyError, ValueError) as error:
            unresolved = [Diagnostic("unreadable-catalog", "/snapshot/indexes", f"{type(error).__name__}: {error}")]
    if unresolved:
        return Acquisition(lock, objects, tuple(catalogs), (), tuple(unresolved))
    pool = ThreadPoolExecutor(policy.workers)
    try:
        results = [*catalogs, *pool.map(reader.read, objects[len(catalogs):])]
    except BaseException:
        reader.stopped = True
        raise
    finally:
        pool.shutdown(cancel_futures=True)
    return Acquisition(lock, objects, tuple(results), tuple(selections),
                       tuple(missing(lock, result) for result in results if not result.path))
