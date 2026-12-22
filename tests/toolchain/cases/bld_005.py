"""BLD-005: the build root's tools are compared with their pins before anything is built with them."""
from pathlib import Path
import dataclasses
import shutil

import evidence
from ferox_image import lock, targets, toolchain

ticket = evidence.Ticket(
    "BLD-005", "Pinned build tools and the outcomes of a comparison",
    limits=("The listed tools are pinned file by file. Every other file of the build root is covered only by the "
            "package versions and the signatures that pacman checked.",
            "The tools of the computer that starts the build are recorded, not pinned.",
            "Matching tools say nothing about the image they make, or about support for a computer."))
INPUTS = ("image/toolchain.json", "image/targets.json", "image/inputs.lock.json")


def compare(work, root: Path, tool: str | None = None, architecture: str = "x86_64") -> dict:
    policy = targets.decode((work / "targets.json").read_bytes())
    snapshot = lock.decode((work / "inputs.lock.json").read_bytes()).snapshot.identity
    approved = toolchain.decode((work / "toolchain.json").read_bytes())
    if tool:
        approved = dataclasses.replace(approved, tools=tuple(item for item in approved.tools if item.name == tool))
    seen = []

    def run():
        seen.append(toolchain.measure(approved, root, policy.base.inventory))
        toolchain.compare(approved, seen[0], architecture, snapshot)

    refused = evidence.refusals(run)
    return {"tools": {item.name: f"{item.package} {item.version}" for item in seen[0].tools} if seen else {},
            "refused": refused, "targets": sorted(set(policy.architectures.values()))}


def copy_of_xorriso(work) -> Path:
    """A root that holds nothing but the package record and the files of one pinned tool."""
    tool, = (item for item in toolchain.decode((work / "toolchain.json").read_bytes()).tools if item.name == "xorriso")
    record, = Path("/var/lib/pacman/local").glob("libisoburn-*/desc")
    for path in (record, *(Path("/") / name for name in tool.files)):
        copy = work / "root" / path.relative_to("/")
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(path.read_bytes())
    return work / "root"


@ticket.reference("Compare the tools of the pinned build root with image/toolchain.json.",
                  expected="Every tool is the pinned one.", require={"refused": [], "targets": ["x86_64"]},
                  inputs=INPUTS)
def known_tools(work):
    return compare(work, Path("/"))


@ticket.contrasting("Change one byte of xorriso in a copy of the root; then remove the file.",
                    expected="Each is refused before any output, with its own reason.",
                    require={
                        "changed": [{"code": "changed-tool", "path": "/tools", "subject": "xorriso",
                                     "related": ["usr/bin/xorriso"]}],
                        "missing": [{"code": "missing-tool", "path": "/tools", "subject": "xorriso",
                                     "related": ["usr/bin/xorriso"]}],
                        "unchanged": [],
                    }, inputs=INPUTS)
def other_tool(work):
    root = copy_of_xorriso(work)
    unchanged = compare(work, root, "xorriso")["refused"]
    with (root / "usr/bin/xorriso").open("ab") as stream:
        stream.write(b"\0")
    changed = compare(work, root, "xorriso")["refused"]
    (root / "usr/bin/xorriso").unlink()
    missing = compare(work, root, "xorriso")["refused"]
    shutil.rmtree(root)  # the package record holds the time of its installation
    return {"unchanged": unchanged, "changed": changed, "missing": missing}


@ticket.contrasting("Keep the tools and ask for aarch64.",
                    expected="The target is refused for a reason of its own, and the list of targets stays the same.",
                    require={"refused": [{"code": "mismatched-target", "path": "/target/architecture",
                                          "subject": "aarch64", "related": []}], "targets": ["x86_64"]},
                    inputs=INPUTS)
def other_target(work):
    return compare(work, Path("/"), architecture="aarch64")
