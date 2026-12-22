"""What the acquisition and admission cases share: a copy of the made-up mirror and a store outside the record."""
from pathlib import Path
from base64 import b64encode
import contextlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import evidence
from make_input_mirror import index
from mirror import Mirror, named

from ferox_image.acquire import Policy, Sources, Store, acquire, objects_of
from ferox_image.admit import admit
from ferox_image.documents import sha256
from ferox_image.lock import decode
from ferox_image.resolve import read_indexes

FIXTURE = "tests/evidence/fixtures/input-mirror"
CORE, EXTRA = (f"repos/2026/01/02/{name}/os/x86_64" for name in ("core", "extra"))
LEAF = f"{CORE}/leaf-1-1-x86_64.pkg.tar"
APP = f"{CORE}/app-2.0-1-x86_64.pkg.tar"
NEXT_CORE = "repos/2026/01/03/core/os/x86_64"
NEWER_LEAF = f"{NEXT_CORE}/leaf-2-1-x86_64.pkg.tar"


class Lab:
    """Use it in a "with" block. Its store is not part of the record, because it holds addresses of this run."""

    def __init__(self, work: Path):
        self.work, self.root = work, work / "input-mirror"
        self.data = (self.root / "inputs.lock.json").read_bytes()
        self.lock = decode(self.data)

    def __enter__(self):
        self.stores = Path(tempfile.mkdtemp(prefix="ferox-stores-"))
        return self

    def __exit__(self, *arguments):
        shutil.rmtree(self.stores)

    def copy(self, name: str) -> Path:
        """Another mirror to change. Leave it out of the record: the case says what it changed."""
        return Path(shutil.copytree(self.root, self.stores / name))

    def locked(self, name: str, edit):
        """A changed lock. It is saved beside the inputs."""
        return decode(evidence.changed(self.root / "inputs.lock.json", name, edit))

    def store(self, name: str = "store") -> Store:
        return Store(self.stores / name)

    def file(self, key: str, store: str = "store") -> Path:
        """Where the store keeps the object of a locked record."""
        return self.store(store).path(next(item for item in objects_of(self.lock) if key in item.users))

    def fill(self, store: str = "store", root: Path | None = None) -> Store:
        """Acquire everything, without a report."""
        with Mirror(root or self.root) as mirror:
            result = acquire(self.lock, self.store(store), Sources((mirror.address,)), Policy(pause=0))
        if result.unresolved:
            raise AssertionError(result.unresolved)
        return self.store(store)

    def admit(self, output: str, store: str = "store", lock=None) -> dict:
        """Run the admission without publishing it, and save its report beside the inputs."""
        report = admit(lock or self.lock, self.store(store)).report()
        (self.work / output).write_text(evidence.spell(report), encoding="utf-8")
        return report

    def acquire(self, output: str, *mirrors: Mirror, store: str = "store", preload: tuple[Path, ...] = (),
                attempts: int = 3, lock=None, **places) -> dict:
        """Run the acquisition, save its report beside the inputs, and return it with fixed names for places."""
        sources = Sources(tuple(mirror.address for mirror in mirrors), preload)
        result = acquire(lock or self.lock, self.store(store), sources, Policy(attempts=attempts, pause=0))
        names = places or {"mirror": mirrors[0]} if mirrors else places
        report = named(result.report(), **names)
        (self.work / output).write_text(evidence.spell(report), encoding="utf-8")
        return report

    @contextlib.contextmanager
    def beside(self, action):
        """Run something in another thread for the length of the block."""
        thread = threading.Thread(target=action, daemon=True)
        thread.start()
        yield
        thread.join(60)

    def wait_for_partial(self, digest: str, size: int, store: str = "store") -> None:
        """Wait until that many bytes of an object are on disk."""
        part = self.store(store).partial / digest.partition(":")[2]
        end = time.monotonic() + 60
        while not (part.is_file() and part.stat().st_size == size):
            if time.monotonic() > end:
                raise TimeoutError(f"{part} did not reach {size} bytes")
            time.sleep(0.01)

    def consumer(self, name: str, mirror: Mirror) -> "Consumer":
        return Consumer(self, name, mirror)


class Consumer:
    """One process of the real command."""

    def __init__(self, lab: Lab, name: str, mirror: Mirror):
        self.name, self.mirror, self.output = name, mirror, lab.stores / f"{name}.json"
        self.process = subprocess.Popen(
            [sys.executable, "-B", evidence.ROOT / "scripts/acquire-image-inputs.py", "--lock",
             lab.root / "inputs.lock.json", "--store", lab.stores / "store", "--mirror", mirror.address, "--report",
             self.output], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

    def wait_for(self, line: str) -> str:
        for found in self.process.stderr:
            if found.strip() == line:
                threading.Thread(target=self.process.stderr.read, daemon=True).start()  # keep the pipe empty
                return line
        raise RuntimeError(f"{self.name} ended without saying: {line}")

    def report(self) -> dict | None:
        if not self.output.exists():
            return None
        return named(evidence.parse_json(self.output.read_bytes()), mirror=self.mirror)


def observation(report: dict, user: str) -> dict:
    return next(item for item in report["observations"] if user in item["users"])


def tries(report: dict, user: str) -> list[list]:
    """Each attempt for one locked record, short."""
    return [[attempt["source"], attempt["outcome"]] for attempt in observation(report, user)["attempts"]]


def reasons(report: dict, section: str = "unresolved") -> list[dict]:
    return [{key: item[key] for key in ("code", "path", "subject", "related")} for item in report[section]]


def states(report: dict) -> dict[str, str]:
    """The state of every locked record in an admission."""
    return {row["key"]: row["state"] for row in report["inputs"]}


def proof(report: dict, key: str) -> dict:
    return report["proofs"][next(row["proof"] for row in report["inputs"] if row["key"] == key)]


def with_signature(lab: Lab, name: str, package: str, signature: bytes | None):
    """The lock with a core index that holds another signature for one package, or none. Returns the filled store too.

    Only the index changes, so everything else about the package still agrees with the lock.
    """
    root = lab.copy(name)
    entries = read_indexes(lab.lock.snapshot, {
        item.repository: (root / f"repos/2026/01/02/{item.repository}/os/x86_64/{item.repository}.db").read_bytes()
        for item in lab.lock.snapshot.indexes})["core"]
    rows = [{"fields": {key.strip("%"): values for key, values in fields.items()}} for fields in entries.values()]
    fields = next(row["fields"] for row in rows if row["fields"]["NAME"] == [package])
    del fields["PGPSIG"]
    if signature:
        fields["PGPSIG"] = [b64encode(signature).decode()]
    data = index(rows)
    (root / CORE / "core.db").write_bytes(data)
    lock = lab.locked(f"{name}.lock.json",
                      lambda lock: lock["snapshot"]["indexes"][0].update(digest=sha256(data)))
    with Mirror(root) as mirror:
        acquire(lock, lab.store(name), Sources((mirror.address,)), Policy(pause=0))
    return lock, name


def identities(report: dict) -> dict[str, str | None]:
    """The digest of every object that is complete, by the first record that needs it."""
    return {item["users"][0]: item["digest"] for item in report["observations"] if item["state"] == "complete"}
