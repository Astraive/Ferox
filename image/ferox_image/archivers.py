"""Find out by a round trip which file properties an archiver keeps, instead of trusting its manual."""
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
import os
import stat
import subprocess
import tempfile

from .documents import Diagnostic, Refusal, refuse

PROPERTIES = ("content", "ownership", "mode", "symbolicLinks", "hardLinks", "times", "extendedAttributes")
XATTRS = ("--xattrs", "--xattrs-include=*.*")


@dataclass(frozen=True)
class Mode:
    """One way to pack and unpack. {tree}, {archive} and {copy} stand for the paths; {copy} is an empty directory."""
    pack: tuple[str, ...]
    unpack: tuple[str, ...]


# How the image build uses its archivers: GNU tar unpacks the bootstrap system, libarchive packs and unpacks the
# initramfs and pacman's packages, and mksquashfs packs the live system that the installer unpacks.
BUILD_MODES = {
    "tar": Mode(("tar", "--create", "--zstd", "--numeric-owner", *XATTRS, "--file={archive}", "--directory={tree}", "."),
                ("tar", "--extract", "--zstd", "--numeric-owner", *XATTRS, "--file={archive}", "--directory={copy}")),
    "bsdtar": Mode(("bsdtar", "--create", "--zstd", "--numeric-owner", "--xattrs", "--file", "{archive}",
                    "--directory", "{tree}", "."),
                   ("bsdtar", "--extract", "--preserve-permissions", "--numeric-owner", "--xattrs", "--file",
                    "{archive}", "--directory", "{copy}")),
    "mksquashfs": Mode(("mksquashfs", "{tree}", "{archive}", "-noappend", "-quiet", "-no-progress", "-comp", "zstd"),
                       ("unsquashfs", "-force", "-quiet", "-no-progress", "-dest", "{copy}", "{archive}")),
}


def make_sample(tree: Path) -> None:
    """A small tree with everything a system image depends on. Needs root, for the owners and the capability."""
    (tree / "usr/bin").mkdir(parents=True)
    (tree / "home/user").mkdir(parents=True)
    (tree / "usr/bin/tool").write_bytes(b"tool\n")
    (tree / "usr/bin/tool-again").hardlink_to(tree / "usr/bin/tool")
    (tree / "usr/bin/helper").write_bytes(b"helper\n")
    (tree / "bin").symlink_to("usr/bin")
    (tree / "home/user/notes").write_bytes(b"notes\n")
    (tree / "home/user/absolute").symlink_to("/usr/bin/tool")
    # cap_net_raw=ep, the way the kernel stores it. It is lost first when an archiver skips such attributes.
    os.setxattr(tree / "usr/bin/helper", "security.capability", bytes.fromhex("0100000200200000000000000000000000000000"))
    for name, owner, mode in (("home/user", 1000, 0o700), ("home/user/notes", 1000, 0o640), ("usr/bin/tool", 0, 0o4755),
                              ("usr/bin/helper", 977, 0o755), ("home/user/absolute", 1000, None)):
        attributes = {"user.sample": b"x"} if name == "home/user/notes" else {}
        capability = os.getxattr(tree / name, "security.capability") if name == "usr/bin/helper" else None
        os.chown(tree / name, owner, owner + 1 if owner else 0, follow_symlinks=False)
        if mode is not None:
            os.chmod(tree / name, mode)
        if capability:  # a change of owner removes it
            attributes["security.capability"] = capability
        for key, value in attributes.items():
            os.setxattr(tree / name, key, value)
    for path in tree.rglob("*"):
        os.utime(path, (1_000_000_000, 1_000_000_000), follow_symlinks=False)


def inventory(tree: Path) -> dict[str, dict]:
    """The properties of every path below a directory, each under the name used in PROPERTIES."""
    result, first = {}, {}
    for path in sorted(tree.rglob("*")):
        name, status = path.relative_to(tree).as_posix(), path.lstat()
        link = path.is_symlink()
        attributes = {} if link else {key: os.getxattr(path, key).hex() for key in sorted(os.listxattr(path))}
        result[name] = {
            "content": path.read_bytes().hex() if path.is_file() and not link else stat.S_IFMT(status.st_mode),
            "ownership": f"{status.st_uid}:{status.st_gid}",
            "mode": None if link else f"{stat.S_IMODE(status.st_mode):04o}",
            "symbolicLinks": str(path.readlink()) if link else None,
            "hardLinks": first.setdefault((status.st_dev, status.st_ino), name),
            "times": status.st_mtime_ns // 1_000_000_000,
            "extendedAttributes": attributes,
        }
    return result


def round_trip(mode: Mode, tree: Path) -> dict[str, dict]:
    """Pack a tree, unpack it elsewhere and take the inventory of the copy."""
    with tempfile.TemporaryDirectory(prefix="ferox-archiver-") as directory:
        paths = {"tree": tree, "archive": Path(directory) / "archive", "copy": Path(directory) / "copy"}
        paths["copy"].mkdir()
        for command in (mode.pack, mode.unpack):
            subprocess.run([part.format(**paths) for part in command], check=True, stdout=subprocess.DEVNULL)
        return inventory(paths["copy"])


def capabilities(before: Mapping[str, dict], after: Mapping[str, dict]) -> dict[str, list[str]]:
    """For each property, the paths that lost it. An empty list means the archiver kept it."""
    return {name: [path for path, values in before.items() if after.get(path, {}).get(name, "absent") != values[name]]
            for name in PROPERTIES}


def probe(modes: Mapping[str, Mode], required: tuple[str, ...] = PROPERTIES) -> dict[str, dict[str, list[str]]]:
    """The capability table of these modes. Refuse when one of them loses a required property."""
    if os.geteuid() != 0:
        raise refuse("needs-root", "/", "only root can give a file to another user, so ownership cannot be tested")
    with tempfile.TemporaryDirectory(prefix="ferox-archiver-") as directory:
        tree = Path(directory) / "tree"
        tree.mkdir()
        make_sample(tree)
        before = inventory(tree)
        table = {name: capabilities(before, round_trip(mode, tree)) for name, mode in modes.items()}
    lost = [Diagnostic("capability-missing", f"/{name}/{feature}", "this mode does not keep it", subject=name,
                       related=tuple(table[name][feature]))
            for name in table for feature in required if table[name][feature]]
    if lost:
        raise Refusal(lost)
    return table
