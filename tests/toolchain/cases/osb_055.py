"""OSB-055: where a compiler runs and what it makes programs for are two separate facts."""
from pathlib import Path

import evidence
from ferox_image import toolchain
from ferox_image.assets import elf_machine

ticket = evidence.Ticket(
    "OSB-055", "Toolchain probe",
    limits=("Two GCC packages of the pinned snapshot. The image build itself compiles nothing.",
            "A probe says what a compiler is for, not that its programs work."))
MANIFEST = "image/toolchain.json"


def compile_sample(work, compiler: str) -> dict:
    """Compile one empty program with a compiler, if it is approved."""
    (work / "sample.c").write_text("int main(void) { return 0; }\n")
    output = work / "sample"
    refused = evidence.refusals(lambda: toolchain.compile_c(
        toolchain.decode((work / "toolchain.json").read_bytes()), Path(compiler), "x86_64", [work / "sample.c"],
        output))
    machine = elf_machine(output.read_bytes()[:20]) if output.exists() else None
    output.unlink(missing_ok=True)
    return {"probe": toolchain.probe_compiler(Path(compiler)), "refused": refused, "compiled": machine}


@ticket.reference("Probe the pinned gcc for the target x86_64 and compile an empty program with it.",
                  expected="Its file, the processor it runs on and its output target are reported.",
                  require={"refused": [], "compiled": "x86_64"}, inputs=(MANIFEST,))
def native_compiler(work):
    return compile_sample(work, "/usr/bin/gcc")


@ticket.contrasting("Use a gcc that runs on the same computer, but makes programs for aarch64.",
                    expected="It is refused before it gets a source file.",
                    require={"compiled": None, "refused": [
                        {"code": "wrong-compiler-target", "path": "/target",
                         "subject": "/usr/bin/aarch64-linux-gnu-gcc", "related": []},
                        {"code": "unapproved-compiler", "path": "/tools",
                         "subject": "/usr/bin/aarch64-linux-gnu-gcc", "related": []}]},
                    inputs=(MANIFEST,))
def compiler_for_another_target(work):
    return compile_sample(work, "/usr/bin/aarch64-linux-gnu-gcc")
