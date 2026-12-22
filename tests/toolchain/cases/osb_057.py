"""OSB-057: a Rust helper is built offline by the pinned compiler, or not at all."""
from pathlib import Path
import os
import shutil
import subprocess
import unittest.mock

import evidence
from ferox_image import toolchain

ticket = evidence.Ticket(
    "OSB-057", "Rust toolchain manifest",
    limits=("Ferox builds its image with Bash and Python. This crate is a test fixture, and no Rust helper is part of "
            "a build.",
            "The compiler is the snapshot's own rust package. rustup and its toolchain files are not used.",
            "The crate has no dependencies, so its lock names only itself.",
            "Every pinned file of rustc, cargo, gcc and binutils is compared. Other files of their packages, such as "
            "the Rust standard library, are covered by the package versions and pacman's checks."))
INPUTS = ("image/toolchain.json", "tests/toolchain/fixtures/step-runner")


def build_and_run(work, compiler: Path) -> dict:
    """Build the helper with a compiler and let it run one step. The step leaves a file behind."""
    helper, built = work / "step-runner-helper", []
    refused = evidence.refusals(lambda: built.append(toolchain.build_rust(
        toolchain.decode((work / "toolchain.json").read_bytes()), compiler, "x86_64", work / "step-runner", helper)))
    if built:
        subprocess.run([helper, "/usr/bin/touch", work / "step-ran"], check=True)
    return {"build": built[0] if built else None, "refused": refused, "helperRan": (work / "step-ran").exists()}


@ticket.reference("Build the smallest helper twice, in two directories, with the pinned compiler and without network.",
                  expected="Compiler, target, dependency lock and binary are identified, and both builds are equal.",
                  require={"refused": [], "helperRan": True, "sameBinary": True}, inputs=INPUTS)
def pinned_compiler(work):
    result = build_and_run(work, Path("/usr/bin/rustc"))
    (work / "elsewhere").mkdir()
    (work / "step-runner").rename(work / "elsewhere/step-runner")
    again = toolchain.build_rust(toolchain.decode((work / "toolchain.json").read_bytes()), Path("/usr/bin/rustc"),
                                 "x86_64", work / "elsewhere/step-runner", work / "elsewhere/helper")
    (work / "elsewhere/step-runner").rename(work / "step-runner")
    return {**result, "sameBinary": again["binary"] == result["build"]["binary"]}


@ticket.contrasting("Replace the compiler by one that reports the same version, but is not the pinned file.",
                    expected="It is refused, so there is no helper and no step runs.",
                    require={"build": None, "helperRan": False, "sameVersion": True,
                             "codes": ["unapproved-compiler"]}, inputs=INPUTS)
def other_compiler(work):
    other = work / "bin/rustc"
    other.parent.mkdir()
    other.write_bytes(Path("/usr/bin/rustc").read_bytes() + b"\0")
    other.chmod(0o755)
    result = build_and_run(work, other)
    probes = [toolchain.probe_compiler(path) for path in (other, Path("/usr/bin/rustc"))]
    # The refusal names the temporary path of this compiler, so only its code can be compared.
    return {"build": result["build"], "helperRan": result["helperRan"],
            "codes": [item["code"] for item in result["refused"]],
            "sameVersion": probes[0]["version"] == probes[1]["version"]}


@ticket.contrasting("Keep the pinned rustc program, which is only a small starter, and change one byte of the compiler "
                    "library that it loads.",
                    expected="It is refused and the library is named, so there is no helper and no step runs.",
                    require={"build": None, "helperRan": False, "refused": [
                        ["unapproved-compiler", ["usr/lib/librustc_driver-50aae87d32cf0b58.so"]]]}, inputs=INPUTS)
def other_compiler_library(work):
    root = work / "root"
    manifest = toolchain.decode((work / "toolchain.json").read_bytes())
    for tool in manifest.tools:
        if tool.name in toolchain.TAKES_PART["rustc"]:
            for name in tool.files:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(Path("/", name), root / name)
    driver, = root.glob("usr/lib/librustc_driver-*.so")
    with driver.open("ab") as stream:
        stream.write(b"\0")
    result = build_and_run(work, root / "usr/bin/rustc")
    shutil.rmtree(root)  # hundreds of megabytes that the manifest already identifies
    # The refusal names the temporary path of this compiler.
    return {**result, "refused": [[item["code"], item["related"]] for item in result["refused"]]}


@ticket.contrasting("Reach the pinned compiler through a link with another cargo beside it, and name a compiler wrapper, "
                    "options and another linker in the environment.",
                    expected="None of them has any effect: the helper is the one of the reference case.",
                    require={"refused": [], "othersRan": [], "sameBinary": True}, inputs=INPUTS)
def other_programs_nearby(work):
    others = work / "others"
    others.mkdir()
    for name in ("cargo", "wrapper", "linker"):
        (others / name).write_text(f"#!/bin/sh\n: >{others}/{name}-ran\nexit 1\n")
        (others / name).chmod(0o755)
    (others / "rustc").symlink_to("/usr/bin/rustc")
    with unittest.mock.patch.dict(os.environ, {
            "RUSTC_WRAPPER": f"{others}/wrapper", "RUSTFLAGS": "-C opt-level=0", "PATH": f"{others}:/usr/bin",
            "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER": f"{others}/linker"}):
        result = build_and_run(work, others / "rustc")
    ran = sorted(path.name for path in others.glob("*-ran"))
    shutil.rmtree(others)  # the scripts hold the temporary path
    plain = build_and_run(work, Path("/usr/bin/rustc"))
    return {**result, "othersRan": ran, "sameBinary": result["build"] == plain["build"]}
