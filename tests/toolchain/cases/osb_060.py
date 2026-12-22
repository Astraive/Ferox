"""OSB-060: the identity of a tool includes the helpers and libraries it really uses."""
from pathlib import Path
import os

import evidence
from ferox_image import toolchain

ticket = evidence.Ticket(
    "OSB-060", "Helper dependency inventory",
    limits=("One archive operation. A tool may use other helpers for another one; `check-image.py helpers` lists them "
            "for any command.",
            "Programs and shared libraries are traced. Scripts read by an interpreter and plain data are not."))
PINS = "image/inputs.json"  # names the snapshot that all tools of the build root come from
INVENTORY = "var/lib/pacman/local"


def pack(work, first_path: str) -> dict:
    """Pack a small tree with tar and zstd, and list everything that took part."""
    (work / "tree").mkdir()
    (work / "tree/file").write_text("content\n")
    files = toolchain.origins(toolchain.trace(
        ["/usr/bin/tar", "--create", "--zstd", "--file", work / "tree.tar.zst", "--directory", work, "tree"],
        env={"PATH": f"{first_path}/usr/bin", "LC_ALL": "C"}), INVENTORY)
    (work / "tree.tar.zst").unlink()  # it holds the time
    for item in files:
        item["path"] = item["path"].replace(str(work), "/WORK")
    return {"files": files, "fingerprint": toolchain.fingerprint(files)}


def named(result: dict, name: str) -> dict:
    return next(item for item in result["files"] if os.path.basename(item["path"]) == name)


@ticket.reference("Trace tar while it makes a zstd archive.",
                  expected="tar, the shell it starts, its helper zstd and their libraries are listed, each with its "
                           "package.",
                  require={"withoutPackage": [], "programs": ["/usr/bin/bash", "/usr/bin/tar", "/usr/bin/zstd"]},
                  inputs=(PINS,))
def pinned_helpers(work):
    result = pack(work, "")
    return {**result, "withoutPackage": [item["path"] for item in result["files"] if not item["package"]],
            "programs": [item["path"] for item in result["files"] if item["path"].startswith("/usr/bin/")]}


@ticket.contrasting("Put another zstd first in the search path, and leave tar as it is.",
                    expected="The fingerprint changes, although tar and its version are the same.",
                    require={"sameTar": True, "sameFingerprint": False, "withoutPackage": ["/WORK/bin/zstd"]},
                    inputs=(PINS,))
def replaced_helper(work):
    before = pack(work, "")
    (work / "bin").mkdir()
    (work / "bin/zstd").write_bytes(Path("/usr/bin/zstd").read_bytes() + b"\0")
    (work / "bin/zstd").chmod(0o755)
    (work / "tree/file").unlink()
    (work / "tree").rmdir()
    after = pack(work, f"{work}/bin:")
    return {"sameTar": named(before, "tar") == named(after, "tar"),
            "sameFingerprint": before["fingerprint"] == after["fingerprint"],
            "fingerprints": [before["fingerprint"], after["fingerprint"]],
            "withoutPackage": [item["path"] for item in after["files"] if not item["package"]]}
