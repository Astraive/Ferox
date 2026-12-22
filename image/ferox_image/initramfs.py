"""Read an initial archive the way the kernel does, without the programs that packed it."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import bz2
import gzip
import lzma
import stat
import subprocess

from .documents import Diagnostic, pointer, refuse, sha256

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

    while True:
        header = part(HEADER)
        if header[:6] != MAGIC:
            raise refuse("invalid-archive", pointer(len(members)), f"an entry starts with {header[:6]!r}",
                         subject=members[-1].name if members else None)
        _, mode, uid, gid, _, mtime, size, *_, length, _ = (
            int(header[place:place + 8], 16) for place in range(6, HEADER, 8))
        name = part(length)[:-1].decode()
        part(-(HEADER + length) % 4)
        content = part(size)
        if name == "TRAILER!!!":
            return tuple(members), start
        part(-size % 4)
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
