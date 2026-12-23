"""The directories of one image build: where it may write, what it needs there, and how far a stopped one got.

A build works in a job directory of its own below WORK. The cache beside the jobs holds only locked inputs. OUTPUT
appears in one step, with everything in it. See docs/architecture/clean-builds.md.
"""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
import errno
import json
import os
import secrets
import shutil
import tempfile

from . import inventory
from .acquire import file_digest, object_name, objects_of
from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, refuse, sha256
from .lock import Lock, decode

# The stages that can be a boundary, in their only order, each with the directory of the job that it makes.
STAGES = {"inputs": "inputs", "prepare": "root", "build": "build"}
MIB = 1 << 20


# --- Layout ---------------------------------------------------------------------


def lay_out(repository: Path, work: Path, output: Path) -> dict[str, Path]:
    """The three areas of a build, with every link followed. Nothing is made, so a refusal leaves nothing behind."""
    areas = {"work": work.resolve(), "output": output.resolve(), "recipe": (repository / "image").resolve()}
    names = list(areas)
    found = [Diagnostic("overlapping-paths", "/", f"{areas[one]} and {areas[other]} are not apart", subject=one,
                        related=(other,))
             for number, one in enumerate(names) for other in names[number + 1:]
             if areas[one] == areas[other] or areas[one] in areas[other].parents or areas[other] in areas[one].parents]
    if os.path.lexists(output) and (not output.is_dir() or any(output.iterdir())):
        found.append(Diagnostic("existing-output", "/", f"{output} exists; an old result must not pass for a new one",
                                subject="output"))
    if found:
        raise Refusal(found)
    return areas


# --- File system ----------------------------------------------------------------


class Properties:
    """What the staging file system has to keep. Each test makes a file of its own and reads it back."""

    def __init__(self, directory: Path):
        self.directory = directory

    def file(self, name: str) -> Path:
        path = self.directory / name
        path.write_bytes(b"sample\n")
        return path

    def symbolicLinks(self) -> bool:  # noqa: N802  # these are the names in the report
        (self.directory / "link").symlink_to("/nowhere")
        return os.readlink(self.directory / "link") == "/nowhere"

    def hardLinks(self) -> bool:  # noqa: N802
        path = self.file("first")
        (self.directory / "second").hardlink_to(path)
        return path.stat().st_ino == (self.directory / "second").stat().st_ino

    def ownership(self) -> bool:
        path = self.file("owned")
        os.chown(path, 977, 978)
        return (path.stat().st_uid, path.stat().st_gid) == (977, 978)

    def modes(self) -> bool:
        path = self.file("program")
        path.chmod(0o4750)
        return path.stat().st_mode & 0o7777 == 0o4750

    def capabilities(self) -> bool:
        path = self.file("capable")
        value = bytes.fromhex("0100000200200000000000000000000000000000")  # cap_net_raw=ep
        os.setxattr(path, "security.capability", value)
        return os.getxattr(path, "security.capability") == value

    def caseSensitiveNames(self) -> bool:  # noqa: N802
        self.file("case")
        return not (self.directory / "CASE").exists()

    def times(self) -> bool:
        path = self.file("old")
        os.utime(path, (1_000_000_001, 1_000_000_001))
        return int(path.stat().st_mtime) == 1_000_000_001


REQUIRED = tuple(name for name in vars(Properties) if not name.startswith("_") and name != "file")


def probe(directory: Path, backend: type[Properties] = Properties) -> dict[str, str]:
    """Try each property in a new directory below the given one. Refuses a file system that lacks one."""
    with tempfile.TemporaryDirectory(prefix="probe-", dir=directory) as scratch:
        properties, result = backend(Path(scratch)), {}
        for name in REQUIRED:
            try:
                result[name] = "kept" if getattr(properties, name)() else "lost"
            except OSError as error:
                result[name] = errno.errorcode.get(error.errno, "failed")
    lost = [Diagnostic("missing-property", f"/{name}", f"the file system of {directory} does not keep it: {state}",
                       subject=name) for name, state in result.items() if state != "kept"]
    if lost:
        raise Refusal(lost)
    return result


# --- Capacity -------------------------------------------------------------------


def worksheet(lock: Lock, store: Path | None = None, completed: Iterable[str] = ()) -> dict[str, dict[str, int]]:
    """An estimate in bytes: what a build uses while it works, and what stays afterwards. Whole stages need nothing more.

    The lock gives the packed size of each package. The factors come from one build of the pinned packages, rounded up:
    unpacked, the image took 2.2 times the size of its packages, and packed again 1.15 times. The build system took
    621 MiB, most of it the unpacked bootstrap system. Kernel and initramfs took 82 MiB, once for each firmware.
    """
    packed = {target: sum(package.size for package in lock.packages if package.target == target)
              for target in ("build", "image")}
    objects = [item for item in objects_of(lock) if item.kind != "signature"]
    inputs = sum(item.size or {"index": 16 * MIB}.get(item.kind, 192 * MIB) for item in objects)
    held = 0
    if store is not None and store.is_dir():
        files = [store / "objects" / object_name(item) for item in objects]
        held = sum(file.stat().st_size for file in files if file.is_file())
    root, payload, boot = packed["image"] * 5 // 2, packed["image"] * 6 // 5, 2 * 100 * MIB
    iso = payload + boot
    working = {"inputs": {"inputs still to fetch": max(inputs - held, 0)},
               "prepare": {"build system": 256 * MIB + 4 * packed["build"]},
               "build": {"root of the image": root, "packed root": payload, "boot files": boot, "ISO": iso,
                         "root unpacked for the check": root, "EFI partition unpacked for the check": boot // 2}}
    return {
        "working": {name: size for stage, rows in working.items() if stage not in set(completed) for name, size in rows.items()},
        "retained": {"inputs": inputs, "result": iso + 16 * MIB},
    }


def free_space(path: Path) -> tuple[int, int]:
    """The file system of the nearest directory that exists, and the bytes that are free there."""
    while not path.exists():
        path = path.parent
    state = os.statvfs(path)
    return path.stat().st_dev, state.f_bavail * state.f_frsize


def check_capacity(sheet: Mapping[str, Mapping[str, int]], work: Path, output: Path,
                   free: Callable[[Path], tuple[int, int]] = free_space) -> None:
    """Refuse a build that would fill a disk. The result is written beside OUTPUT before WORK is cleaned up."""
    needed = {"work": sum(sheet["working"].values()), "output": sheet["retained"]["result"]}
    (work_disk, work_free), (output_disk, output_free) = free(work), free(output)
    if work_disk == output_disk:
        needed = {"work": sum(needed.values())}
    found = [Diagnostic("insufficient-space", f"/{area}", f"{path} needs {-(-needed[area] // MIB)} MiB and has "
                        f"{have // MIB} MiB; free some, or name a directory on another disk", subject=area)
             for area, path, have in (("work", work, work_free), ("output", output, output_free))
             if area in needed and have < needed[area]]
    if found:
        raise Refusal(found)


# --- Jobs -----------------------------------------------------------------------


def components(repository: Path, lock: Lock) -> dict[str, str]:
    """Everything that decides what a build makes, by part. A change of any part makes another job."""
    image, own = repository / "image", {"inputs.lock.json", "toolchain.json", "profile"}
    operations = [[operation.id, sha256((repository / operation.path).read_bytes())] for operation in lock.recipe.operations]
    recipes = {(repository / operation.path).resolve() for operation in lock.recipe.operations}
    rest = [path for top in (image, repository / "scripts") for path in sorted(top.rglob("*"))
            if path.is_file() and path.suffix != ".pyc" and path.resolve() not in recipes
            and path.relative_to(top).parts[0] not in own]
    return {
        "lock": lock.identity,
        "recipe": sha256(canonical_bytes(operations)),  # in the order they run
        "toolchain": sha256((image / "toolchain.json").read_bytes()),
        "profile": sha256(canonical_bytes(contents(image / "profile"))),
        "builder": sha256(canonical_bytes([[path.relative_to(repository).as_posix(), sha256(path.read_bytes())]
                                           for path in rest])),
    }


def contents(tree: Path) -> list[list[str]]:
    """What git keeps of a tree: names, bytes, links and whether a file is a program."""
    return [[name, row.get("digest") or row.get("target") or "", "x" if int(row["mode"], 8) & 0o100 else ""]
            for name, row in inventory.take(tree).items() if row["type"] != "directory"]


@dataclass(frozen=True)
class Job:
    directory: Path
    identity: str
    components: Mapping[str, str]
    build: str  # a random name for this run of the job, or the run that it goes on with
    completed: Mapping[str, str]  # stage: the identity of what it made
    resumed: bool = False

    @property
    def next(self) -> str | None:
        return next((stage for stage in STAGES if stage not in self.completed), None)

    def save(self) -> None:
        part = self.directory / "job.json.part"
        part.write_text(json.dumps({
            "kind": "ferox-build-job", "schemaVersion": 1, "identity": self.identity, "build": self.build,
            "resumed": self.resumed, "components": dict(self.components),
            "completed": [{"stage": stage, "made": made} for stage, made in self.completed.items()]}, indent=2) + "\n",
            encoding="utf-8")
        os.replace(part, self.directory / "job.json")

    def seal(self, stage: str) -> str:
        return inventory.identity(inventory.take(self.directory / STAGES[stage]))

    def complete(self, stage: str) -> "Job":
        """Record a boundary. Only the successor of the last one can follow it."""
        if stage != self.next:
            raise refuse("out-of-order", "/completed", f"the stage after {list(self.completed)} is {self.next}",
                         subject=stage)
        job = Job(self.directory, self.identity, self.components, self.build,
                  {**self.completed, stage: self.seal(stage)}, self.resumed)
        job.save()
        return job


def load(directory: Path) -> Job:
    value = parse_json((directory / "job.json").read_bytes())
    try:
        return Job(directory, value["identity"], value["components"], value["build"],
                   {row["stage"]: row["made"] for row in value["completed"]}, value["resumed"])
    except (KeyError, TypeError) as error:
        raise refuse("unreadable-job", "/", f"{directory}: {type(error).__name__}: {error}") from error


def open_job(work: Path, parts: Mapping[str, str], resume: bool,
             tell: Callable[[str], None] = lambda message: None) -> Job:
    """Start a job, or go on with a stopped one of the same parts after its last whole stage.

    Without `resume` a job has a directory of its own that nothing else uses. With it, the directory goes by the parts,
    so another lock, recipe or toolchain can never find it.
    """
    identity = sha256(canonical_bytes(dict(parts)))
    short = identity.partition(":")[2][:16]
    new = Job(work, identity, dict(parts), secrets.token_hex(16), {})
    if not resume:
        directory = Path(tempfile.mkdtemp(prefix=f"job-{short}-", dir=work))
        directory.chmod(0o755)
    else:
        directory = work / f"job-{short}"
        for other in sorted(work.glob("job-" + "[0-9a-f]" * 16)):
            if other != directory and (kept := [name for name in STAGES.values() if (other / name).exists()]):
                discard(other, kept)
                tell(f"{other.name} is for other inputs; only its record and logs were kept")
        if (directory / "job.json").is_file():
            return _go_on(load(directory), identity, tell)
        directory.mkdir(exist_ok=True)
        discard(directory, STAGES.values())  # what a run left that was stopped before it had a record
    job = Job(directory, identity, new.components, new.build, {})
    job.save()
    return job


def _go_on(old: Job, identity: str, tell: Callable[[str], None]) -> Job:
    if old.identity != identity:
        raise refuse("other-job", "/identity", f"{old.directory} is for {old.identity}, not {identity}")
    good: dict[str, str] = {}
    for stage, made in zip(STAGES, old.completed.values()):
        if not (old.directory / STAGES[stage]).is_dir() or old.seal(stage) != made:
            tell(f"{stage} changed after it was complete, so it is made again")
            break
        good[stage] = made
    left = [STAGES[stage] for stage in STAGES if stage not in good and (old.directory / STAGES[stage]).exists()]
    discard(old.directory, left)
    job = Job(old.directory, identity, old.components, old.build, good, resumed=bool(good))
    job.save()
    tell(f"going on after: {', '.join(good) or 'nothing'}; not reused: {', '.join(left) or 'nothing'}; next: {job.next}")
    return job


def discard(directory: Path, names: Iterable[str]) -> None:
    """Delete unfinished work. Its log is kept beside it, under a name that no stage writes."""
    for name in names:
        path = directory / name
        if not path.exists():
            continue
        if mounted(path):
            raise refuse("still-mounted", "/", f"something is mounted in {path}; it was left alone")
        for log in path.glob("*.log"):
            os.replace(log, directory / f"stopped-{log.stem}-{len(list(directory.glob('stopped-*'))) + 1}.log")
        shutil.rmtree(path)


def mounted(path: Path, table: Path = Path("/proc/self/mountinfo")) -> bool:
    places = [Path(inventory.unescaped(line.split(b" ")[4])) for line in table.read_bytes().split(b"\n") if line]
    return any(place == path or path in place.parents for place in places)


# --- Result ---------------------------------------------------------------------


def check_result(directory: Path, names: Iterable[str]) -> dict[str, str]:
    """A result is whole when it has exactly the named files and SHA256SUMS is right about each."""
    names, sums = set(names), directory / "SHA256SUMS"
    present = {path.name for path in directory.iterdir()}
    found = [Diagnostic("incomplete-result", f"/{name}", "is missing" if name not in present else "is not part of a result",
                        subject=name) for name in sorted(present ^ {*names, "SHA256SUMS"})]
    listed = {}
    if sums.is_file():
        listed = {name: digest for digest, name in (line.split(None, 1) for line in sums.read_text().splitlines())}
        for name in sorted(names & present):
            digest = file_digest(directory / name).partition(":")[2]
            if listed.get(name) != digest:
                found.append(Diagnostic("changed-result", f"/{name}", f"has {digest}, not {listed.get(name)}", subject=name))
    if found:
        raise Refusal(found)
    return listed


def staged(output: Path) -> Path:
    """A private directory beside OUTPUT, so on the same file system. Nobody takes it for a result by its name."""
    output.parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f".{output.name}.part-", dir=output.parent))


def promote(part: Path, output: Path, names: Iterable[str]) -> None:
    """Give a whole result its name in one step. An earlier result under that name is never touched."""
    check_result(part, names)
    for path in (*part.iterdir(), part):
        handle = os.open(path, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
    part.chmod(0o755)
    try:
        os.rename(part, output)  # replaces nothing but an empty directory
    except OSError as error:
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR):
            raise refuse("existing-output", "/", f"{output} exists; it was left as it is", subject="output") from error
        raise
