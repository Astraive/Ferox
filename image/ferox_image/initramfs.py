"""Read an initial archive the way the kernel does, without the programs that packed it."""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
import bz2
import gzip
import json
import lzma
import re
import stat
import subprocess

from . import linkage
from .assets import elf_machine, interpreter
from .documents import Diagnostic, Refusal, pointer, refuse, sha256
from .modules import MODULES, Tree, audit_lookup, select_tree
from .roots import locate

# What lib/decompress.c of the kernel knows: the first bytes, and the option that builds the decoder.
ENCODINGS = {
    "gzip": (b"\x1f\x8b", "CONFIG_RD_GZIP"), "bzip2": (b"BZh", "CONFIG_RD_BZIP2"),
    "lzma": (b"\x5d\x00\x00", "CONFIG_RD_LZMA"), "xz": (b"\xfd7zXZ\x00", "CONFIG_RD_XZ"),
    "lzo": (b"\x89LZ", "CONFIG_RD_LZO"), "lz4": (b"\x02!L\x18", "CONFIG_RD_LZ4"),
    "zstd": (b"\x28\xb5\x2f\xfd", "CONFIG_RD_ZSTD")}
MAGIC = b"070701"
HEADER = 110
KINDS = {stat.S_IFREG: "file", stat.S_IFDIR: "directory", stat.S_IFLNK: "link", stat.S_IFCHR: "character device",
         stat.S_IFBLK: "block device", stat.S_IFIFO: "pipe", stat.S_IFSOCK: "socket"}


@dataclass(frozen=True)
class Member:
    """One entry. The content of a link is its target."""
    name: str
    mode: int
    uid: int
    gid: int
    mtime: int
    content: bytes

    @property
    def kind(self) -> str:
        return KINDS.get(stat.S_IFMT(self.mode), "unknown")

    @property
    def permissions(self) -> str:
        return f"{stat.S_IMODE(self.mode):04o}"

    @property
    def target(self) -> str:
        return self.content.decode()

    def describe(self) -> dict:
        value = {"kind": self.kind, "mode": self.permissions, "owner": f"{self.uid}:{self.gid}", "mtime": self.mtime}
        if self.kind == "file":
            value |= {"size": len(self.content), "digest": sha256(self.content)}
        return value | ({"target": self.target} if self.kind == "link" else {})


@dataclass(frozen=True)
class Archive:
    segments: tuple[tuple[str, tuple[Member, ...]], ...]  # each with its encoding, "none" when it is not compressed

    @property
    def members(self) -> dict[str, Member]:
        """What the kernel has after it unpacked everything. A later segment replaces a file of an earlier one."""
        return {member.name: member for _, members in self.segments for member in members}


def encoding_of(data: bytes) -> str | None:
    if data[:6] == MAGIC:
        return "none"
    return next((name for name, (magic, _) in ENCODINGS.items() if data.startswith(magic)), None)


def check_encoding(data: bytes, options: Mapping[str, str]) -> dict:
    """Whether this kernel can unpack an archive that starts with these bytes."""
    encoding = encoding_of(data)
    if encoding is None:
        raise refuse("unknown-encoding", "/encoding", "the kernel has no decoder for an archive that starts with "
                     f"{data[:6].hex()}; what a later program can read does not count")
    option = "CONFIG_BLK_DEV_INITRD" if encoding == "none" else ENCODINGS[encoding][1]
    if options.get(option, "n") != "y":
        raise refuse("unsupported-encoding", "/encoding", f"the kernel was built without the {encoding} decoder",
                     subject=option)
    return {"framing": "newc", "compression": encoding, "option": option}


def unpack(data: bytes, encoding: str) -> bytes:
    if encoding == "zstd":  # the standard library has it only from Python 3.14
        run = subprocess.run(["zstd", "-dcq"], input=data, capture_output=True, check=False)
        if run.returncode:
            raise refuse("incomplete-archive", "/", f"zstd: {run.stderr.decode().strip()}")
        return run.stdout
    reader = {"gzip": gzip.decompress, "bzip2": bz2.decompress, "xz": lzma.decompress, "lzma": lzma.decompress}
    if encoding not in reader:
        raise refuse("unknown-encoding", "/encoding", f"this reader has no decoder for {encoding}")
    try:
        return reader[encoding](data)
    except (OSError, EOFError, ValueError, lzma.LZMAError) as error:
        raise refuse("incomplete-archive", "/", f"{encoding}: {error}") from error


def read_segment(data: bytes, start: int) -> tuple[tuple[Member, ...], int]:
    """Read one cpio archive up to its end mark. Anything less is refused, however much of it can be read."""
    members: list[Member] = []

    def part(length: int) -> bytes:
        nonlocal start
        if start + length > len(data):
            raise refuse("incomplete-archive", pointer(len(members)), f"the archive ends {start + length - len(data)} "
                         f"bytes too early, after {len(members)} complete entries",
                         subject=members[-1].name if members else None)
        value, start = data[start:start + length], start + length
        return value

    def damaged(message: str) -> Refusal:
        return refuse("invalid-archive", pointer(len(members)), message, subject=members[-1].name if members else None)

    def text(value: bytes) -> str:
        """A name or the target of a link."""
        try:
            decoded = value.decode()
        except UnicodeDecodeError:
            decoded = ""
        if not decoded or "\0" in decoded:
            raise damaged(f"{value[:40]!r} is not a name")
        return decoded

    while True:
        header = part(HEADER)
        if header[:6] != MAGIC:
            raise damaged(f"an entry starts with {header[:6]!r}")
        if not re.fullmatch(rb"[0-9A-Fa-f]*", header[6:]):
            raise damaged("the header of an entry holds something else than numbers")
        _, mode, uid, gid, _, mtime, size, *_, length, _ = (
            int(header[place:place + 8], 16) for place in range(6, HEADER, 8))
        name = text(part(length).removesuffix(b"\0"))
        part(-(HEADER + length) % 4)
        content = part(size)
        if name == "TRAILER!!!":
            return tuple(members), start
        part(-size % 4)
        if stat.S_ISLNK(mode):
            text(content)
        members.append(Member(name.removeprefix("./").strip("/") or ".", mode, uid, gid, mtime, content))


def read_archive(data: bytes) -> Archive:
    """Read every segment: plain ones, and at the end one that may be compressed."""
    segments, start = [], 0
    while start < len(data):
        if not data[start]:  # padding
            start += 1
            continue
        encoding = encoding_of(data[start:start + 6])
        if encoding is None:
            raise refuse("unknown-encoding", "/encoding", f"no archive starts with {data[start:start + 6].hex()}")
        if encoding == "none":
            members, start = read_segment(data, start)
            segments.append((encoding, members))
            continue
        inner = read_archive(unpack(data[start:], encoding))
        segments += [(encoding, members) for _, members in inner.segments]
        break
    if not segments:
        raise refuse("incomplete-archive", "/", "there is no archive")
    for number, (_, members) in enumerate(segments):
        names = [member.name for member in members]
        if len(set(names)) < len(names):
            raise refuse("duplicate-member", pointer(number), "an entry is there twice",
                         subject=next(name for name in names if names.count(name) > 1))
    return Archive(tuple(segments))


def compare(before: Iterable[Member], after: Iterable[Member]) -> list[Diagnostic]:
    """Every entry in which two archives differ, and whether the order does."""
    left, right = ({member.name: member.describe() for member in members} for members in (before, after))
    found = []
    for name in sorted(left.keys() | right.keys()):
        old, new = left.get(name), right.get(name)
        if old is None or new is None:
            found.append(Diagnostic("different-member", pointer(name), "is only in the " +
                                    ("second" if old is None else "first"), subject=name))
        elif old != new:
            fields = [f"{key} {old.get(key)} became {new.get(key)}" for key in sorted(old.keys() | new.keys())
                      if old.get(key) != new.get(key)]
            found.append(Diagnostic("different-member", pointer(name), "; ".join(fields), subject=name))
    if not found and list(left) != list(right):
        found.append(Diagnostic("different-order", "/", "the same entries are in another order"))
    return found


# What is inside.

def extract(archive: Archive, directory: Path) -> Path:
    """Write files, directories and links below an empty directory. Modes and owners are left out."""
    for name, member in sorted(archive.members.items()):
        place = directory / name
        if ".." in place.relative_to(directory).parts or any(
                parent.is_symlink() for parent in place.parents if parent.is_relative_to(directory)):
            raise refuse("invalid-archive", pointer(name), "leads out of the archive", subject=name)
        place.parent.mkdir(parents=True, exist_ok=True)
        if member.kind == "directory":
            place.mkdir(exist_ok=True)
        elif member.kind == "link":
            place.symlink_to(member.target)
        elif member.kind == "file":
            place.write_bytes(member.content)
    return directory


def module_files(archive: Archive) -> tuple[frozenset[str], Callable[[str], bytes]]:
    members = archive.members
    return (frozenset(name for name, member in members.items() if name.startswith(f"{MODULES}/")
                      and member.kind == "file"), lambda name: members[name].content)


def check_modules(archive: Archive, release: str, source: Tree) -> Tree:
    """The packed modules, if each is the file of the selected release and the lookup files fit them."""
    names, read = module_files(archive)
    if foreign := sorted(name for name in names if not name.startswith(f"{MODULES}/{release}/")):
        raise Refusal([Diagnostic("foreign-release", pointer(name), f"does not belong to {release}", subject=name,
                                  related=(release,)) for name in foreign])
    tree = select_tree(names, read)
    if changed := [name for name in tree.files.values()
                   if name not in source.names or tree.read(name) != source.read(name)]:
        raise Refusal([Diagnostic("foreign-module", pointer(name), f"is not the file of {release}", subject=name)
                       for name in changed])
    audit_lookup(tree, {name: tree.read(name) for name in tree.names if name.endswith(".bin")})
    return tree


def check_directories(archive: Archive, required: Iterable[str]) -> dict:
    """The directories that the first program needs, with their type and numeric owner."""
    members, found = archive.members, []
    for name in required:
        member = members.get(name)
        if member is None:
            found.append(Diagnostic("missing-directory", pointer(name), "must be a directory", subject=name))
        elif member.kind != "directory":
            found.append(Diagnostic("wrong-type", pointer(name), f"must be a directory, but it is a {member.kind}",
                                    subject=name))
        elif (member.permissions, member.uid, member.gid) != ("0755", 0, 0):
            found.append(Diagnostic("wrong-owner", pointer(name), "must be 0755 and owned by 0:0, but it is "
                                    f"{member.permissions} and {member.uid}:{member.gid}", subject=name))
    if found:
        raise Refusal(found)
    return {name: members[name].describe() for name in required}


def shebang(content: bytes) -> str | None:
    line = content.partition(b"\n")[0]
    return line[2:].split()[0].decode("utf-8", "replace") if line.startswith(b"#!") and line[2:].split() else None


def check_programs(archive: Archive, root: Path) -> dict[str, dict]:
    """Resolve the interpreter and the libraries of everything that can be started, inside the archive only.

    `root` holds the extracted archive. The computer this runs on is never looked at.
    """
    members = archive.members
    result, found = {}, []
    for name, member in sorted(members.items()):
        if member.kind != "file" or not member.mode & 0o111 or (".so" in name and interpreter(member.content) is None):
            continue
        program, chain = root / name, []
        if script := shebang(member.content):
            program = locate(root, script)
            chain = [script]
            if program is None:
                found.append(Diagnostic("missing-interpreter", pointer(name), f"starts with {script}, which is not in "
                                        "the archive", subject=name, related=(script,)))
                continue
        elif elf_machine(member.content[:20]) is None:
            found.append(Diagnostic("not-a-program", pointer(name), "is executable, but it is neither a program nor a "
                                    "script", subject=name))
            continue
        try:
            linked = linkage.check(program, root, f"/{program.relative_to(root)}")
        except Refusal as refusal:
            found += [Diagnostic(item.code, pointer(name), item.message, subject=name,
                                 related=(item.subject, *item.related)) for item in refusal.diagnostics]
            continue
        # Libraries are only read, but the kernel starts the interpreter of a script and the loader of a program.
        started = [program.relative_to(root).as_posix(), *(path.lstrip("/") for asked, path in linked["runtime"].items()
                                                           if asked.startswith("/"))]
        if closed := [path for path in started if not members[path].mode & 0o111]:
            found += [Diagnostic("unusable-interpreter", pointer(name), f"needs {path}, which has mode "
                                 f"{members[path].permissions}", subject=name, related=(path,)) for path in closed]
            continue
        result[name] = {"interpreter": chain, "runtime": linked["runtime"]}
    if found:
        raise Refusal(found)
    return result


def check_entry(archive: Archive, name: str, programs: Mapping[str, dict] | None = None) -> dict:
    """The first program: a regular file that can be started, with a complete chain below it."""
    member = archive.members.get(name)
    if member is None:
        raise refuse("missing-entry", pointer(name), "the kernel finds no first program", subject=name)
    if member.kind != "file" or not member.mode & 0o100:
        raise refuse("unusable-entry", pointer(name), f"the kernel cannot start a {member.kind} with mode "
                     f"{member.permissions}", subject=name)
    if programs is not None and name not in programs:
        raise refuse("unusable-entry", pointer(name), "its interpreter or libraries are incomplete", subject=name)
    return {"entry": name, **member.describe(), **(programs or {}).get(name, {})}


def check_commands(archive: Archive, programs: Mapping[str, dict], commands: Iterable[str]) -> dict[str, str]:
    """The program behind each name that the first scripts call, if it is there and can be started."""
    members = archive.members
    behind = {name: locate_name(members, name) for name in commands}
    if missing := sorted(name for name, target in behind.items() if target not in programs):
        raise Refusal([Diagnostic("missing-command", pointer(name), "the start calls it, but the archive has no program "
                                  "behind this name", subject=name) for name in missing])
    return behind


def optional_libraries(content: bytes) -> set[str]:
    """The libraries that a program says it opens itself (the .note.dlopen convention)."""
    names = set()
    for note in re.findall(rb'\[\{"(?:feature|soname)[^\0]*\}\]', content):
        for item in json.loads(note):
            names |= set(item.get("soname", ()))
    return names


@dataclass(frozen=True)
class Rule:
    """Why files are in the archive, and where they come from."""
    paths: tuple[str, ...]
    consumer: str
    source: str | None = None  # another place in the root; with a slash at the end, the directory of it
    generated: str | None = None  # by what, for a file that no package holds


def bill_of_materials(archive: Archive, rules: Iterable[Rule], known: Mapping[str, tuple[str, str]], root: Path,
                      programs: Mapping[str, dict], packages: Mapping[str, str], directories: Iterable[str]) -> list[dict]:
    """Name the origin and the first consumer of every entry. An entry without both was not reviewed, and a rule
    that explains no file means that something the start needs is absent.

    `known` has the origin and consumer of modules and early firmware. `packages` names the owner of each file of the
    root, `directories` the ones that the first program needs although they are empty.
    """
    members, rules = archive.members, tuple(rules)
    libraries: dict[str, set[str]] = {}
    for name, item in programs.items():
        for path in item["runtime"].values():
            libraries.setdefault(path.lstrip("/"), set()).add(f"library of {name}")
    for name, member in members.items():
        for library in optional_libraries(member.content) if member.kind == "file" else ():
            libraries.setdefault(locate_name(members, f"usr/lib/{library}"), set()).add(f"{name} opens it when needed")
    parents = {parent.as_posix() for name in members for parent in Path(name).parents}

    def origin(name: str, member: Member, source: str | None, generated: str | None = None) -> str | None:
        if generated and not source:
            return generated
        place = source + name if source and source.endswith("/") else source or name
        owner = generated or packages.get(place)
        same = owner and (root / place).is_file() and (root / place).read_bytes() == member.content
        return f"{owner}, /{place}" if same else None

    def explain(name: str, member: Member) -> tuple[str | None, str | None]:
        if member.kind == "link":
            target = locate_name(members, name)
            return "made by mkinitcpio", (f"another name of {target}" if target in members or target.startswith("proc/")
                                          else None)
        if member.kind == "directory":
            return "made by mkinitcpio", ("a place that /init needs" if name in directories else
                                          "holds the entries below it" if name in parents else None)
        if name in known:
            return known[name]
        for rule in rules:
            if any(fnmatchcase(name, pattern) for pattern in rule.paths):
                return origin(name, member, rule.source, rule.generated), rule.consumer
        return origin(name, member, None), "; ".join(sorted(libraries.get(name, ()))) or None

    rows, found = [], []
    for rule in rules:
        for pattern in rule.paths:
            if not any(member.kind == "file" and fnmatchcase(name, pattern) for name, member in members.items()):
                found.append(Diagnostic("missing-member", pointer(pattern), f"is not in the archive: {rule.consumer}",
                                        subject=pattern))
    for name, member in sorted(members.items()):
        writable = member.kind != "link" and member.mode & 0o022
        # mkinitcpio keeps the mode of a program, so only the bits of the package's own file are expected.
        borrowed = member.mode & 0o6000 and not ((root / name).is_file() and (root / name).stat().st_mode & 0o6000
                                                 == member.mode & 0o6000)
        if (member.uid, member.gid) != (0, 0) or writable or borrowed:
            found.append(Diagnostic("unsafe-member", pointer(name), f"has mode {member.permissions} and belongs to "
                                    f"{member.uid}:{member.gid}", subject=name))
        source, consumer = explain(name, member) if member.kind in ("file", "link", "directory") else (None, None)
        if consumer is None or source is None:
            found.append(Diagnostic("unowned-member", pointer(name), "no early action uses it" if consumer is None
                                    else "is not the file of an image package", subject=name))
        rows.append({"path": name, "origin": source, "consumer": consumer})
    if found:
        raise Refusal(found)
    return rows


def locate_name(members: Mapping[str, Member], name: str) -> str:
    """Follow the links of the archive. The result need not exist."""
    waiting, path = [part for part in reversed(name.split("/")) if part], []
    for _ in range(100):
        if not waiting:
            break
        part = waiting.pop()
        if part == "..":
            path = path[:-1]
        elif part != ".":
            member = members.get("/".join((*path, part)))
            if member and member.kind == "link":
                path = [] if member.target.startswith("/") else path
                waiting += [item for item in reversed(member.target.split("/")) if item]
            else:
                path.append(part)
    return "/".join(path)
