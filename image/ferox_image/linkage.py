"""Find the libraries a target program needs, and only accept them from the target's own root.

This reads the program with readelf instead of starting it: a dynamic loader started here would also use the
libraries of the build system.
"""
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
import os
import re
import subprocess

from .assets import elf_machine
from .documents import Diagnostic, Refusal, refuse
from .roots import locate

DEFAULT_DIRECTORIES = ("/usr/lib", "/lib")


@dataclass(frozen=True)
class Dynamic:
    interpreter: str | None
    needed: tuple[str, ...]
    search: tuple[str, ...]  # RUNPATH or RPATH, as written


def read_dynamic(path: Path) -> Dynamic:
    return next(iter(read_all(path.parent, [path.name]).values()))


def read_all(root: Path, names: Iterable[str]) -> dict[str, Dynamic]:
    """What ELF files ask for, by their path below `root`. Many go to one readelf, since a root has thousands."""
    names, result = list(names), {}
    for start in range(0, len(names), 200):
        part = names[start:start + 200]
        text = subprocess.run(["readelf", "--wide", "--program-headers", "--dynamic", "--", *(f"./{name}" for name in part)],
                              cwd=root, check=True, text=True, stdout=subprocess.PIPE, env={**os.environ, "LC_ALL": "C"}).stdout
        sections = [text] if len(part) == 1 else re.split(r"^File: \./.*\n", text, flags=re.MULTILINE)[1:]
        if len(sections) != len(part):
            raise refuse("unreadable-program", "/", f"readelf described {len(sections)} of {len(part)} files", subject=part[0])
        result |= {name: describe(section) for name, section in zip(part, sections)}
    return result


def describe(text: str) -> Dynamic:
    interpreter = re.search(r"\[Requesting program interpreter: (.+)\]", text)
    search = re.findall(r"\((?:RUNPATH|RPATH)\)\s+Library (?:runpath|rpath): \[(.*)\]", text)
    return Dynamic(interpreter[1] if interpreter else None,
                   tuple(re.findall(r"\(NEEDED\)\s+Shared library: \[(.+)\]", text)),
                   tuple(part for value in search for part in value.split(":") if part))


def loader_directories(root: Path, name: str = "/etc/ld.so.conf") -> Iterator[str]:
    """The directories that the root's own loader configuration adds."""
    path = locate(root, name)
    for line in path.read_text(encoding="utf-8").splitlines() if path else ():
        words = line.partition("#")[0].split()
        if words[:1] == ["include"]:
            directory = locate(root, os.path.dirname(words[1]))
            for included in sorted(directory.glob(os.path.basename(words[1]))) if directory else ():
                yield from loader_directories(root, f"{os.path.dirname(words[1])}/{included.name}")
        elif words:
            yield words[0]


def check(program: Path, root: Path, installed_as: str = "/usr/bin/program", builder: Path | None = None) -> dict:
    """Resolve the interpreter and every library inside `root`, and those that these need in turn.

    `builder` is only looked at to say that a missing library exists there. It is never used.
    """
    machine = elf_machine(program.read_bytes()[:20])
    if machine is None:
        raise refuse("not-a-program", "/", "this is not an ELF file", subject=program.name)
    defaults = [*loader_directories(root), *DEFAULT_DIRECTORIES]
    found, problems = {}, []
    waiting = [(program, installed_as)]
    seen = set()

    def missing(name, user, directories):
        copies = [str(path) for directory in directories
                  if builder and (path := locate(builder, f"{directory}/{name}"))]
        note = f"; the build system has {copies[0]}, which does not count" if copies else ""
        problems.append(Diagnostic("unresolved-library", "/needed", f"the target root does not have it{note}",
                                   subject=name, related=(user,)))

    while waiting:
        path, user = waiting.pop(0)
        dynamic = read_dynamic(path)
        if dynamic.interpreter and path == program:  # libc names one as well, for its own use
            if real := locate(root, dynamic.interpreter):
                found[dynamic.interpreter] = f"/{real.relative_to(root)}"
            else:
                missing(os.path.basename(dynamic.interpreter), user, [os.path.dirname(dynamic.interpreter)])
        own = [item.replace("${ORIGIN}", "$ORIGIN").replace("$ORIGIN", os.path.dirname(user))
               for item in dynamic.search]
        for name in dynamic.needed:
            if name in seen:
                continue
            seen.add(name)
            directories = [*own, *defaults]
            candidates = (locate(root, f"{directory}/{name}") for directory in directories)
            real = next((item for item in candidates if item and elf_machine(item.read_bytes()[:20]) == machine), None)
            if real is None:
                missing(name, user, directories)
                continue
            found[name] = f"/{real.relative_to(root)}"
            waiting.append((real, found[name]))
    if problems:
        raise Refusal(problems)
    return {"machine": machine, "runtime": found}
