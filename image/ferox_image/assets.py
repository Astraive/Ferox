"""Look inside package files, so that a label such as "any" cannot carry a program for the wrong processor."""
from collections.abc import Iterator
from pathlib import Path
import struct
import subprocess
import tarfile

from .documents import Diagnostic, Refusal, refuse, sha256
from .lock import Package
from .targets import Policy

GENERIC = "any"
MACHINES = {3: "i386", 8: "mips", 20: "ppc", 40: "arm", 62: "x86_64", 164: "hexagon", 183: "aarch64", 243: "riscv",
            247: "bpf"}


def elf_machine(head: bytes) -> str | None:
    """The processor an ELF file is for, or None for every other file."""
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return None
    number = int.from_bytes(head[18:20], "big" if head[5] == 2 else "little")
    if number == 62 and head[4] == 1:
        return "x32"  # same number, other programs
    return MACHINES.get(number, f"elf-machine-{number}")


def interpreter(data: bytes) -> str | None:
    """The loader that the kernel starts for this program, or None for a static program or a plain library."""
    if elf_machine(data[:20]) is None or data[5] != 1:
        return None
    wide = data[4] == 2
    table, = struct.unpack_from("<Q" if wide else "<I", data, 32 if wide else 28)
    size, count = struct.unpack_from("<HH", data, 54 if wide else 42)
    for start in range(table, table + size * count, size):
        kind, = struct.unpack_from("<I", data, start)
        if kind == 3:  # PT_INTERP
            offset, = struct.unpack_from("<Q" if wide else "<I", data, start + (8 if wide else 4))
            return data[offset:data.index(b"\0", offset)].decode()
    return None


def members(path: Path) -> Iterator[tuple[str, bytes]]:
    """Each regular file of a pacman package with its first bytes. .PKGINFO comes whole."""
    def read(archive):
        for member in archive:
            if member.isfile():
                yield member.name, archive.extractfile(member).read(None if member.name == ".PKGINFO" else 20)

    if path.suffix != ".zst":
        with tarfile.open(path) as archive:
            yield from read(archive)
        return
    # tarfile only learned zstd in Python 3.14.
    with subprocess.Popen(["zstd", "--decompress", "--quiet", "--stdout", "--", path],
                          stdout=subprocess.PIPE) as process:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            yield from read(archive)
        process.stdout.read()
    if process.returncode:
        raise refuse("unreadable-package", "/", f"zstd ended with status {process.returncode}", subject=path.name)


def classify(policy: Policy, package: Package, path: Path) -> dict:
    """Admit one locked package file under the rule for its declared architecture.

    A package for "any" is data: it may hold no program at all. A native package may only hold programs for its
    own architecture. Files under a declared foreignCode path are neither; they are counted apart.
    """
    if (digest := sha256(path.read_bytes())) != package.digest:
        raise refuse("digest-mismatch", "/digest", f"the file is {digest}", subject=package.key)
    problems, programs, foreign, information = [], 0, {}, ""
    for name, head in members(path):
        if name == ".PKGINFO":
            information = head.decode("utf-8")
        machine = elf_machine(head)
        if machine is None:
            continue
        declared = next((item.path for item in policy.foreign_code if name.startswith(item.path)), None)
        if declared:
            foreign[declared] = foreign.get(declared, 0) + 1
        elif policy.architectures.get(machine) is None or package.architecture not in (machine, GENERIC):
            problems.append(Diagnostic("mismatched-executable", f"/{name}", f"a program for {machine} in a package "
                                       f"for {package.architecture}", subject=package.key))
        elif package.architecture == GENERIC:
            problems.append(Diagnostic("executable-in-generic", f"/{name}", f"a program for {machine} in a package "
                                       "that claims to be data", subject=package.key))
        else:
            programs += 1
    declared = [line.removeprefix("arch = ") for line in information.splitlines() if line.startswith("arch = ")]
    if declared != [package.architecture]:
        problems.append(Diagnostic("conflicting-architecture", "/.PKGINFO", f"the package says {declared}, and the "
                                   f"lock says {package.architecture}", subject=package.key))
    if problems:
        raise Refusal(problems)
    return {"package": package.key, "rule": "portable-data" if package.architecture == GENERIC else "native-programs",
            "programs": programs, "foreignCode": foreign}
