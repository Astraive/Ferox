"""The pinned tools of the build root: what they are, where they come from, and what they make.

Three things stay apart. Host tools run on whatever Linux computer starts the build; they are recorded, not pinned.
Build-root tools come from the pinned snapshot and must match image/toolchain.json. What the target needs at run time
is neither: it is the "image" list of the input lock.
"""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import tempfile

from .acquire import file_digest
from .assets import elf_machine, interpreter
from .documents import Diagnostic, Refusal, canonical_bytes, parse_json, refuse, sha256
from .lock import NAME, RELATIVE_PATH, VERSION, Fields
from .roots import Installed, locate, owners, read_root

KIND = "ferox-toolchain"
USES = ("image", "compile")


@dataclass(frozen=True)
class Tool:
    name: str
    use: str  # "image": the ISO build runs it; "compile": only for native and Rust helpers, which no build has yet
    package: str
    version: str
    files: Mapping[str, str]  # the program and the files that do its work, with their digests


@dataclass(frozen=True)
class Toolchain:
    snapshot: str  # identity of the pinned package indexes
    architecture: str
    triples: Mapping[str, str]  # what each compiler calls the target
    host: tuple[str, ...]
    tools: tuple[Tool, ...]


def decode(data: bytes) -> Toolchain:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "kind schemaVersion snapshot target host tools")
    if top.value.get("kind") != KIND or top.value.get("schemaVersion") != 1:
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r}, version 1")
    target = Fields(found, top.value.get("target"), ("target",), "architecture gcc rustc")
    tools = []
    for number, item in enumerate(top.items("tools")):
        name = item.get("name") if isinstance(item, dict) else None
        fields = Fields(found, item, ("tools", number), "name use package version files", subject=name)
        files = Fields(found, fields.value.get("files"), (*fields.path, "files"),
                       " ".join(fields.value.get("files") or ()), subject=name)
        tools.append(Tool(fields.text("name", NAME), fields.text("use", choices=USES), fields.text("package", NAME),
                          fields.text("version", VERSION), {path: files.digest(path, "artifact")
                                                            for path in files.value}))
        if not files.value or not all(re.fullmatch(RELATIVE_PATH, path) for path in files.value):
            files.wrong("invalid-value", None, "must name at least one file, by a path without a leading slash")
    names = [tool.name for tool in tools]
    if len(set(names)) < len(names):
        top.wrong("duplicate-identity", "tools", "a tool is listed twice")
    result = Toolchain(top.digest("snapshot", "index"), target.text("architecture", NAME),
                       {name: target.text(name, NAME) for name in ("gcc", "rustc")}, top.names("host"), tuple(tools))
    if found:
        raise Refusal(found)
    return result


def serialize(toolchain: Toolchain) -> bytes:
    return (json.dumps({
        "kind": KIND, "schemaVersion": 1, "snapshot": toolchain.snapshot,
        "target": {"architecture": toolchain.architecture, **toolchain.triples},
        "host": list(toolchain.host),
        "tools": [vars(tool) for tool in toolchain.tools]}, indent=2) + "\n").encode()


def measure(toolchain: Toolchain, root: Path, inventory: str) -> Toolchain:
    """The same list of tools with the versions and digests that a root really has. A missing file is refused."""
    packages = read_root(root, inventory).packages
    tools, missing = [], []
    for tool in toolchain.tools:
        paths = {name: locate(root, name) for name in tool.files}
        absent = [name for name, path in paths.items() if path is None or not path.is_file()]
        if absent or tool.package not in packages:
            missing.append(Diagnostic("missing-tool", "/tools", f"the build root does not have it, from "
                                      f"{tool.package} {tool.version}", subject=tool.name, related=tuple(absent)))
            continue
        tools.append(replace(tool, version=packages[tool.package].version,
                             files={name: sha256(path.read_bytes()) for name, path in paths.items()}))
    if missing:
        raise Refusal(missing)
    return replace(toolchain, tools=tuple(tools))


def compare(approved: Toolchain, measured: Toolchain, architecture: str, snapshot: str) -> None:
    """Refuse a changed target, snapshot or tool, each under a code of its own. Neither list is changed."""
    problems = []
    if architecture != approved.architecture:
        problems.append(Diagnostic("mismatched-target", "/target/architecture", f"these tools are approved for "
                                   f"{approved.architecture} only", subject=architecture))
    if snapshot != approved.snapshot:
        problems.append(Diagnostic("changed-snapshot", "/snapshot", "the tools were pinned for other package indexes",
                                   subject=snapshot))
    for tool, other in zip(approved.tools, measured.tools, strict=True):
        if tool != other:
            files = tuple(name for name in tool.files if tool.files[name] != other.files[name])
            problems.append(Diagnostic("changed-tool", "/tools", f"approved is {tool.package} {tool.version}, here is "
                                       f"{other.version}", subject=tool.name, related=files))
    if problems:
        raise Refusal(problems)


def host_tools(names: Iterable[str]) -> dict[str, dict]:
    """Record the tools of this computer that start the build. Their versions differ between computers."""
    paths = {name: shutil.which(name) for name in names}
    if missing := [name for name, path in paths.items() if path is None]:
        raise Refusal(Diagnostic("missing-tool", "/host", "this computer does not have it", subject=name)
                      for name in missing)
    result = {}
    for name, path in paths.items():
        output = subprocess.run([path, "--version"], text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=False).stdout.splitlines()
        result[name] = {"path": os.path.realpath(path), "digest": sha256(Path(path).read_bytes()),
                        "version": output[0] if output else "not reported"}
    return result


# Compilers

# The pinned tools that take part when one of the compilers runs. rustc lets gcc link its programs.
TAKES_PART = {"gcc": ("gcc", "binutils"), "rustc": ("rustc", "cargo", "gcc", "binutils")}


def environment(root: Path, **more: str) -> dict[str, str]:
    """All that a compiler gets to see. Variables of the caller can name other programs, options and headers."""
    return {"PATH": str(root / "usr/bin"), "LC_ALL": "C.UTF-8", **more}


def installation(executable: Path, kind: str) -> Path | None:
    """The root that a compiler runs from, when it is at its usual place there."""
    place = ("usr", "bin", kind)
    return Path(*executable.parts[:-3]) if executable.parts[-3:] == place else None


def probe_compiler(path: Path) -> dict[str, str]:
    """Ask a compiler what it is, without compiling anything."""
    def ask(*arguments):
        return subprocess.run([real, *arguments], check=True, text=True, stdout=subprocess.PIPE,
                              env=environment(Path("/"))).stdout.strip()

    real = Path(os.path.realpath(path))
    data = real.read_bytes()
    if "rustc" in real.name:
        facts = dict(line.split(": ", 1) for line in ask("--version", "--verbose").splitlines() if ": " in line)
        version, target = facts["release"], facts["host"]  # rustc builds for its host unless told otherwise
    else:
        version, target = ask("-dumpfullversion"), ask("-dumpmachine")
    return {"executable": str(real), "digest": sha256(data), "version": version,
            "host": elf_machine(data[:20]) or "not an ELF program", "target": target}


def approve_compiler(toolchain: Toolchain, kind: str, path: Path, architecture: str) -> dict[str, str]:
    """Accept a compiler only when it makes programs for the target and is the pinned one, with all that it uses.

    The program itself can be a small starter, so every pinned file of every tool that takes part is compared, in the
    root that the compiler runs from. The host is the processor it runs on, which says nothing about the target.
    """
    found = probe_compiler(path)
    problems = []
    if architecture != toolchain.architecture or found["target"] != toolchain.triples[kind]:
        problems.append(Diagnostic("wrong-compiler-target", "/target", f"it makes programs for {found['target']}, and "
                                   f"the approved target is {toolchain.triples[kind]}", subject=found["executable"]))
    root = installation(Path(found["executable"]), kind)
    pinned = {tool.name: tool.files for tool in toolchain.tools}
    if root is None:
        problems.append(Diagnostic("unapproved-compiler", "/tools", f"it is not usr/bin/{kind} of a build root",
                                   subject=found["executable"]))
    else:
        other = tuple(sorted(name for tool in TAKES_PART[kind] for name, digest in pinned.get(tool, {tool: ""}).items()
                             if (file := locate(root, name)) is None or not file.is_file()
                             or file_digest(file) != digest))
        if other:
            problems.append(Diagnostic("unapproved-compiler", "/tools", f"{len(other)} files are not the pinned ones",
                                       subject=found["executable"], related=other))
    if problems:
        raise Refusal(problems)
    return found


def compile_c(toolchain: Toolchain, compiler: Path, architecture: str, sources: Iterable[Path], output: Path,
              *options: str) -> dict[str, str]:
    """Check the compiler first, so that an unapproved one never gets a source file."""
    found = approve_compiler(toolchain, "gcc", compiler, architecture)
    subprocess.run([found["executable"], "-o", output, *options, *sources], check=True,
                   env=environment(installation(Path(found["executable"]), "gcc")))
    return found


def refuse_cargo_configuration(directory: Path) -> None:
    """Cargo has no option to ignore these files. Its home, which it also reads, is new and empty."""
    found = [str(place / ".cargo" / name) for place in directory.resolve().parents for name in ("config.toml", "config")
             if (place / ".cargo" / name).exists()]
    if found:
        raise refuse("foreign-configuration", "/cargo", "cargo would read this file; move it, or set TMPDIR to another place",
                     related=tuple(found))


def build_rust(toolchain: Toolchain, compiler: Path, architecture: str, crate: Path, output: Path) -> dict:
    """Build one crate offline from its committed Cargo.lock with the pinned compiler, and identify the result.

    Cargo is the one beside the compiler. It starts in an empty directory with empty wrappers and options. It still reads
    a configuration file from every directory above, where a [profile] can change the result, so one there is refused.
    """
    found = approve_compiler(toolchain, "rustc", compiler, architecture)
    root = installation(Path(found["executable"]), "rustc")
    crate = crate.absolute()
    with tempfile.TemporaryDirectory(prefix="ferox-cargo-") as directory:
        refuse_cargo_configuration(Path(directory))
        lock = crate / "Cargo.lock"
        before = sha256(lock.read_bytes())
        linker = f"CARGO_TARGET_{found['target'].upper().replace('-', '_')}_LINKER"
        subprocess.run([root / "usr/bin/cargo", "build", "--quiet", "--release", "--locked", "--offline",
                        "--target", found["target"], "--target-dir", directory,
                        "--manifest-path", crate / "Cargo.toml"], check=True, cwd=directory,
                       env=environment(root, RUSTC=found["executable"], CARGO_HOME=f"{directory}/home",
                                       RUSTC_WRAPPER="", RUSTC_WORKSPACE_WRAPPER="", RUSTFLAGS="",
                                       **{linker: str(root / "usr/bin/gcc")}))
        made, = (path for path in Path(directory, found["target"], "release").iterdir()
                 if path.is_file() and os.access(path, os.X_OK))
        shutil.copyfile(made, output)
    output.chmod(0o755)
    data = output.read_bytes()
    return {"compiler": found, "dependencyLock": before, "binary": {"machine": elf_machine(data[:20]),
                                                                    "digest": sha256(data)}}


# Helpers that a tool starts or loads

OPENED = re.compile(r'\b(execve|open|openat)\((?:AT_FDCWD, )?"([^"]+)", (.*)\) = \d+$', re.MULTILINE)


def trace(command: list[str | Path], **options) -> tuple[str, ...]:
    """Run a command and list every program it started and every shared library that was loaded for one of them."""
    with tempfile.TemporaryDirectory(prefix="ferox-trace-") as directory:
        log = Path(directory) / "log"
        subprocess.run(["strace", "--follow-forks", "--quiet=all", "--string-limit=4096",
                        "--trace=execve,open,openat", "--signal=none", "--successful-only", f"--output={log}", "--",
                        *command], check=True, **options)
        return effective_files(log.read_text(encoding="utf-8", errors="replace"))


def effective_files(log: str) -> tuple[str, ...]:
    """Programs and libraries in an strace log, by their real paths.

    The kernel loads the interpreter of a script and the loader of a program without a call of its own, so these are
    read from the file.
    """
    result = set()

    def add(path: str) -> None:
        real = os.path.realpath(path)
        if real in result:
            return
        result.add(real)
        data = Path(real).read_bytes()
        following = data[2:].split(b"\n")[0].split()[0].decode() if data[:2] == b"#!" else interpreter(data)
        if following:
            add(following)

    for call, path, rest in OPENED.findall(log):
        if not path.startswith("/") or not os.path.isfile(path):
            continue
        if call == "execve" or rest.startswith("O_RDONLY") and is_shared(path):
            add(path)
    return tuple(sorted(result))


def is_shared(path: str) -> bool:
    with open(path, "rb") as stream:
        head = stream.read(20)
    return elf_machine(head) is not None and head[16:18] in (b"\3\0", b"\0\3")  # ET_DYN


def origins(paths: Iterable[str], inventory: str, root: Path = Path("/")) -> list[dict]:
    """Each file with its digest and the package it came from; no package means that nothing vouches for it."""
    owned: dict[str, Installed] = owners(root, inventory)
    result = []
    for path in paths:
        package = owned.get(path.lstrip("/"))
        result.append({"path": path, "digest": sha256((root / path.lstrip("/")).read_bytes()),
                       "package": f"{package.name} {package.version}" if package else None})
    return result


def fingerprint(files: list[dict]) -> str:
    """One digest for the effective set. It changes with any helper, whatever version the main tool reports."""
    return sha256(canonical_bytes(files))
