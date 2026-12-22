"""Read pacman package files without unpacking them."""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import subprocess
import tarfile

ZSTD = b"\x28\xb5\x2f\xfd"


@contextmanager
def opened(path: Path):
    """A stream of the members of a package, so read each one before going to the next."""
    with path.open("rb") as file:
        compressed = file.read(4) == ZSTD
    if not compressed:
        with tarfile.open(path, "r|*") as archive:
            yield archive
        return
    # Python reads zstd only from version 3.14 on.
    with subprocess.Popen(["zstd", "--decompress", "--stdout", "--quiet", "--", path], stdout=subprocess.PIPE) as zstd:
        try:
            with tarfile.open(fileobj=zstd.stdout, mode="r|") as archive:
                yield archive
        finally:
            zstd.kill()  # the reader may have seen enough


def contents(path: Path, prefix: str) -> dict[str, bytes]:
    with opened(path) as archive:
        return {member.name: archive.extractfile(member).read()
                for member in archive if member.isfile() and member.name.startswith(prefix)}


def information(path: Path, name: str) -> dict[str, list[str]]:
    """The "key = value" lines of .PKGINFO or .BUILDINFO, which come first in a package. Empty without the file."""
    fields: dict[str, list[str]] = {}
    with opened(path) as archive:
        for member in archive:
            if member.name == name:
                for line in archive.extractfile(member).read().decode("utf-8").splitlines():
                    if " = " in line and not line.startswith("#"):
                        key, _, value = line.partition(" = ")
                        fields.setdefault(key, []).append(value)
                break
            if not member.name.startswith("."):
                break
    return fields


def inventory(path: Path) -> dict[str, str]:
    """What a package installs: each file with its digest, and each symbolic link with its target."""
    found: dict[str, str] = {}
    with opened(path) as archive:
        for member in archive:
            if member.name.startswith(".") and "/" not in member.name:
                continue  # pacman's own data
            if member.isfile():
                digest = hashlib.file_digest(archive.extractfile(member), "sha256")
                found[member.name] = "sha256:" + digest.hexdigest()
            elif member.issym():
                found[member.name] = f"link:{member.linkname}"
            elif member.islnk():
                found[member.name] = found[member.linkname]
    return found
