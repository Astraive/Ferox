"""OSB-056: a target program may only depend on libraries of the target root."""
from pathlib import Path
import subprocess

import evidence
from ferox_image import linkage, lock, toolchain
from ferox_image.documents import sha256

ticket = evidence.Ticket(
    "OSB-056", "Linkage provenance report",
    limits=("One small C program. Nothing compiled this way is in an image.",
            "Only libraries that a program names are followed, not those it opens while it runs.",
            "The target root is made of a few locked image packages, unpacked without their install scripts."))
INPUTS = ("image/toolchain.json", "image/inputs.lock.json")
CACHE = Path("/var/cache/pacman/pkg")
SOURCE = """#include <stdio.h>
const char *zlibVersion(void);
int main(void) { return puts(zlibVersion()) < 0; }
"""


def make_target_root(work, *names: str) -> tuple[Path, dict[str, str]]:
    """Unpack locked packages of the image, after checking their digests."""
    root = work / "target"
    root.mkdir()
    packages = {package.name: package for package in lock.decode((work / "inputs.lock.json").read_bytes()).packages
                if package.target == "image"}
    for name in names:
        path = CACHE / packages[name].filename
        if sha256(path.read_bytes()) != packages[name].digest:
            raise ValueError(f"{path} is not the locked file")
        subprocess.run(["bsdtar", "--extract", "--file", path, "--directory", root, "--exclude", ".*"], check=True)
    return root, {name: packages[name].digest for name in names}


def build_and_check(work, root: Path, *options: str) -> dict:
    (work / "version.c").write_text(SOURCE)
    program = work / "version"
    toolchain.compile_c(toolchain.decode((work / "toolchain.json").read_bytes()), Path("/usr/bin/gcc"), "x86_64",
                        [work / "version.c"], program, f"--sysroot={root}", *options, "-lz")
    reports = []
    refused = evidence.refusals(lambda: reports.append(linkage.check(program, root, builder=Path("/"))))
    program.unlink()
    return {"report": reports[0] if reports else None, "refused": refused,
            "outsideTargetRoot": [path for path in (reports[0]["runtime"].values() if reports else ())
                                  if not (root / path[1:]).is_file()]}


def discard(root: Path) -> None:
    """Hundreds of unpacked files are not results of the case."""
    subprocess.run(["rm", "-rf", "--", root], check=True)


@ticket.reference("Build a program that uses zlib against a root with the locked glibc and zlib.",
                  expected="The loader and every library are files of the target root.",
                  require={"refused": [], "outsideTargetRoot": [], "report": {"machine": "x86_64", "runtime": {
                      "/lib64/ld-linux-x86-64.so.2": "/usr/lib/ld-linux-x86-64.so.2",
                      "ld-linux-x86-64.so.2": "/usr/lib/ld-linux-x86-64.so.2",
                      "libc.so.6": "/usr/lib/libc.so.6", "libz.so.1": "/usr/lib/libz.so.1.4"}}},
                  inputs=INPUTS)
def everything_in_the_target(work):
    root, packages = make_target_root(work, "filesystem", "glibc", "linux-api-headers", "zlib")
    result = build_and_check(work, root)
    discard(root)
    return {**result, "packages": packages}


@ticket.contrasting("Leave zlib out of the target root and let the linker take the copy of the build system.",
                    expected="The library is reported as unresolved. The copy of the build system does not count.",
                    require={"report": None, "refused": [{"code": "unresolved-library", "path": "/needed",
                                                          "subject": "libz.so.1", "related": ["/usr/bin/program"]}],
                             "builderHasIt": True},
                    inputs=INPUTS)
def library_only_on_the_builder(work):
    root, packages = make_target_root(work, "filesystem", "glibc", "linux-api-headers")
    result = build_and_check(work, root, "-L/usr/lib")
    discard(root)
    return {**result, "packages": packages, "builderHasIt": Path("/usr/lib/libz.so.1").exists()}
