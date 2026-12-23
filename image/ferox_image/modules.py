"""The kernel's modules and their firmware: what a driver needs, and whether all of it is there.

Names are module names as the kernel spells them, with underscores. Paths start below a root directory.
"""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import cached_property
from pathlib import Path
import lzma
import gzip
import re
import struct
import subprocess
import tarfile

from .documents import Diagnostic, Refusal, pointer, refuse, sha256
from .kernel import Build

MODULES = "usr/lib/modules"
FIRMWARE = "usr/lib/firmware"
STORED = {"zstd": b"\x28\xb5\x2f\xfd", "xz": b"\xfd7zXZ\x00", "gzip": b"\x1f\x8b", "none": b"\x7fELF"}


@dataclass(frozen=True)
class Module:
    name: str
    path: str  # below the directory of the release
    encoding: str
    stored: str  # digest of the file as it is
    unpacked: str  # digest of the module in it
    info: Mapping[str, tuple[str, ...]]

    @property
    def depends(self) -> tuple[str, ...]:
        return tuple(name for value in self.info.get("depends", ()) for name in value.split(",") if name)

    @property
    def optional(self) -> dict[str, tuple[str, ...]]:
        """What modprobe tries to load as well, before or after this module, and only if it is there."""
        found: dict[str, list[str]] = {"pre": [], "post": [], "weak": list(self.info.get("weakdep", ()))}
        for value in self.info.get("softdep", ()):
            when = "pre"
            for word in value.replace("pre:", " pre: ").replace("post:", " post: ").split():
                if word in ("pre:", "post:"):
                    when = word[:-1]
                else:
                    found[when].append(word)
        return {when: tuple(map(canonical, names)) for when, names in found.items() if names}


@dataclass(frozen=True)
class Tree:
    """The modules of one kernel release."""
    release: str
    names: frozenset[str]  # every file below the directory of the release
    read: Callable[[str], bytes]
    cache: dict = field(default_factory=dict, compare=False)

    @cached_property
    def files(self) -> dict[str, str]:
        return {canonical(match[1]): name for name in sorted(self.names)
                if (match := re.search(r"([^/]+)\.ko(?:\.\w+)?$", name))}

    @cached_property
    def builtin(self) -> dict[str, str]:
        text = self.read("modules.builtin").decode() if "modules.builtin" in self.names else ""
        return {canonical(Path(line).stem): line for line in text.splitlines()}

    @cached_property
    def builtin_aliases(self) -> dict[str, tuple[str, ...]]:
        data = self.read("modules.builtin.modinfo") if "modules.builtin.modinfo" in self.names else b""
        found: dict[str, list[str]] = {}
        for name, value in re.findall(rb"([^\0=.]+)\.alias=([^\0]*)", data):
            found.setdefault(canonical(name.decode()), []).append(value.decode())
        return {name: tuple(values) for name, values in found.items()}

    def module(self, name: str) -> Module:
        if name not in self.cache:
            self.cache[name] = read_module(name, self.files[name], self.read(self.files[name]))
        return self.cache[name]

    def aliases(self, name: str) -> tuple[str, ...]:
        return self.builtin_aliases.get(name, ()) if name in self.builtin else self.module(name).info.get("alias", ())


def canonical(name: str) -> str:
    return name.replace("-", "_")


def read_module(name: str, path: str, data: bytes) -> Module:
    encoding = next((key for key, magic in STORED.items() if data.startswith(magic)), None)
    if encoding is None:
        raise refuse("unreadable-module", pointer(path), "is not a module in any known encoding", subject=name)
    try:
        content = {"none": bytes, "xz": lzma.decompress, "gzip": gzip.decompress, "zstd": lambda packed: subprocess.run(
            ["zstd", "-dcq"], input=packed, capture_output=True, check=True).stdout}[encoding](data)
        info: dict[str, list[str]] = {}
        for entry in elf_section(content, ".modinfo").split(b"\0"):
            key, separator, value = entry.decode("utf-8", "replace").partition("=")
            if separator:
                info.setdefault(key, []).append(value)
    except (OSError, EOFError, ValueError, LookupError, struct.error, lzma.LZMAError,
            subprocess.CalledProcessError) as error:
        raise refuse("unreadable-module", pointer(path), f"cannot be read: {error}", subject=name) from error
    return Module(name, path, encoding, sha256(data), sha256(content), {key: tuple(value) for key, value in info.items()})


def elf_section(data: bytes, wanted: str) -> bytes:
    """The bytes of one section of a 64-bit little-endian ELF file; none when it has no such section."""
    table, = struct.unpack_from("<Q", data, 40)
    size, count, strings = struct.unpack_from("<HHH", data, 58)

    def section(number: int) -> tuple[int, int, int]:
        name, = struct.unpack_from("<I", data, table + number * size)
        return name, *struct.unpack_from("<QQ", data, table + number * size + 24)

    _, names, _ = section(strings)
    for number in range(count):
        name, offset, length = section(number)
        if data[names + name:data.index(b"\0", names + name)] == wanted.encode():
            return data[offset:offset + length]
    return b""


# Where a tree comes from.

def files_below(root: Path) -> tuple[frozenset[str], Callable[[str], bytes]]:
    """The module files of an unpacked root."""
    base = root / MODULES
    return (frozenset(path.relative_to(root).as_posix() for path in base.rglob("*") if path.is_file()),
            lambda name: (root / name).read_bytes())


def package_files(package: Path) -> tuple[frozenset[str], Callable[[str], bytes]]:
    """The module files in a package that is not installed."""
    with subprocess.Popen(["zstd", "-dcq", "--", package], stdout=subprocess.PIPE) as process:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            files = {member.name: archive.extractfile(member).read() for member in archive
                     if member.isfile() and member.name.startswith(f"{MODULES}/")}
        process.stdout.read()
    if process.returncode:
        raise refuse("unreadable-package", "/", f"zstd ended with status {process.returncode}", subject=package.name)
    return frozenset(files), files.__getitem__


def select_tree(names: Iterable[str], read: Callable[[str], bytes], build: Build | None = None) -> Tree:
    """Find the tree of one build. A directory name is only a label, so several trees need a build to choose by."""
    found: dict[str, set[str]] = {}
    for name in names:
        if name.startswith(f"{MODULES}/") and name.count("/") > 3:
            release, _, rest = name.removeprefix(f"{MODULES}/").partition("/")
            found.setdefault(release, set()).add(rest)
    trees = [Tree(release, frozenset(rest), lambda name, base=f"{MODULES}/{release}/": read(base + name))
             for release, rest in sorted(found.items())]
    if not trees:
        raise refuse("missing-tree", f"/{MODULES}", "there are no modules")
    releases = tuple(tree.release for tree in trees)
    if build is None:
        if len(trees) > 1:
            raise refuse("ambiguous-tree", f"/{MODULES}", "several trees, and no build to choose one by", related=releases)
        return trees[0]
    for tree in trees:
        if {"modules.order", "modules.builtin"} <= tree.names and (build.moduleOrder, build.builtinModules) == tuple(
                sha256(tree.read(name)) for name in ("modules.order", "modules.builtin")):
            if len(trees) > 1:
                raise refuse("foreign-tree", f"/{MODULES}", "there is a tree of another build beside the selected one",
                             subject=tree.release, related=tuple(name for name in releases if name != tree.release))
            return tree
    raise refuse("foreign-tree", f"/{MODULES}", "no tree here has the module list of the reviewed build",
                 subject=build.release, related=releases)


def beside(tree: Tree, kernel: Tree) -> Tree:
    """The modules of an initramfs, together with what its kernel has built in. The initramfs holds no list of that."""
    lists = {"modules.builtin", "modules.builtin.modinfo"}
    return Tree(tree.release, tree.names | lists & kernel.names,
                lambda name: (kernel if name in lists else tree).read(name))


def index(tree: Tree) -> dict:
    """Each module with its stored path, and what is built in."""
    return {"release": tree.release, "modules": {name: f"{MODULES}/{tree.release}/{path}"
                                                 for name, path in tree.files.items()}, "builtin": tree.builtin}


# What a driver needs.

def provider(tree: Tree, name: str) -> str:
    """Where a driver is. An empty directory is no evidence that it is built in."""
    if name in tree.builtin:
        return "built in"
    if name in tree.files:
        return tree.files[name]
    raise refuse("missing-support", pointer(name), "is neither built in nor a module of this release", subject=name)


@dataclass(frozen=True)
class Closure:
    modules: tuple[Module, ...]  # each once, after everything it needs
    users: Mapping[str, tuple[str, ...]]  # of each module, the ones that name it

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(module.name for module in self.modules)


def closure(tree: Tree, required: Iterable[str], vermagic: str | None = None) -> Closure:
    """The modules that the required drivers cannot work without, from what the module files say themselves."""
    order: dict[str, Module] = {}
    users: dict[str, list[str]] = {}
    found: list[Diagnostic] = []

    def visit(name: str, chain: tuple[str, ...]) -> None:
        if chain:
            users.setdefault(name, []).append(chain[-1])
        if name in tree.builtin or name in order or name in chain:
            return
        if name not in tree.files:
            found.append(Diagnostic("missing-dependency" if chain else "missing-support", pointer(name),
                                    "is needed, but it is neither built in nor a module of this release",
                                    subject=name, related=(*chain, name)))
            return
        module = tree.module(name)
        built_for = " ".join(module.info.get("vermagic", ("no version",))).strip()
        if vermagic is not None and built_for != vermagic:
            found.append(Diagnostic("foreign-module", pointer(module.path), f"was built for another kernel: {built_for}",
                                    subject=name, related=(vermagic, built_for)))
        for item in module.depends:
            visit(canonical(item), (*chain, name))
        order.setdefault(name, module)

    for name in required:
        visit(canonical(name), ())
    if found:
        raise Refusal(found)
    return Closure(tuple(order.values()), {name: tuple(sorted(set(names))) for name, names in users.items()})


def companions(tree: Tree, modules: Closure) -> dict:
    """Mandatory and optional dependencies, kept apart. An absent companion is noted, not reported as an error."""
    result = {}
    for module in modules.modules:
        optional = {}
        for when, names in module.optional.items():
            for name in names:
                present = name in tree.files or name in tree.builtin
                optional[name] = {"order": when, "present": present,
                                  **({} if present else {"effect": f"{module.name} works without what {name} adds"})}
        result[module.name] = {"mandatory": list(module.depends), "optional": optional}
    return result


def decoders(options: Mapping[str, str]) -> tuple[str, ...]:
    """The module encodings that this kernel unpacks itself. No library of a later root counts."""
    if options.get("CONFIG_MODULES") != "y":
        return ()
    compressed = [name for name in ("gzip", "xz", "zstd") if options.get(f"CONFIG_MODULE_COMPRESS_{name.upper()}") == "y"]
    return ("none", *compressed) if options.get("CONFIG_MODULE_DECOMPRESS") == "y" else ("none",)


def encodings(modules: Closure, readable: Iterable[str]) -> dict:
    """The stored and the unpacked identity of each module, if the early loader can read it."""
    if found := [Diagnostic("unreadable-module", pointer(module.path), f"is stored with {module.encoding}, and the early "
                            f"loader reads only {', '.join(readable) or 'nothing'}", subject=module.name)
                 for module in modules.modules if module.encoding not in readable]:
        raise Refusal(found)
    return {module.name: {"path": module.path, "encoding": module.encoding, "stored": module.stored,
                          "unpacked": module.unpacked} for module in modules.modules}


# The lookup files of depmod.

def read_index(data: bytes) -> dict[str, tuple[str, ...]]:
    """Read one of depmod's binary index files: a tree of characters with values at its nodes."""
    magic, version, root = struct.unpack_from(">III", data)
    if (magic, version >> 16) != (0xB007F457, 2):
        raise refuse("unknown-index", "/", f"is not a module index of version 2: {data[:8].hex()}")
    result: dict[str, tuple[str, ...]] = {}

    def text(place: int) -> tuple[str, int]:
        end = data.index(b"\0", place)
        return data[place:end].decode(), end + 1

    waiting = [(root, "")]
    while waiting:
        offset, key = waiting.pop()
        place = offset & 0x0FFFFFFF
        if offset & 0x80000000:
            prefix, place = text(place)
            key += prefix
        if offset & 0x20000000:
            first, last = data[place], data[place + 1]
            children = struct.unpack_from(f">{last - first + 1}I", data, place + 2)
            place += 2 + 4 * len(children)
            waiting += [(child, key + chr(first + number)) for number, child in enumerate(children) if child]
        if offset & 0x40000000:
            count, = struct.unpack_from(">I", data, place)
            place, values = place + 4, []
            for _ in range(count):
                value, place = text(place + 4)  # after its priority
                values.append(value)
            result[key] = tuple(values)
    return result


def audit_lookup(tree: Tree, indexes: Mapping[str, bytes]) -> dict:
    """Compare depmod's files with the modules that are really beside them, and with what these say about themselves."""
    found: list[Diagnostic] = []
    dependencies, aliases, symbols = (read_index(indexes[name]) if name in indexes else None
                                      for name in ("modules.dep.bin", "modules.alias.bin", "modules.symbols.bin"))
    for name, value in (("modules.dep.bin", dependencies), ("modules.alias.bin", aliases)):
        if value is None:
            raise refuse("missing-lookup", pointer(name), "without it modprobe finds no module", subject=name)
    for name, (line, *_) in sorted(dependencies.items()):
        path, _, needs = line.partition(":")
        for item in (path, *needs.split()):
            if item not in tree.names:
                found.append(Diagnostic("stale-lookup", "/modules.dep.bin", f"{item} is not among the staged modules",
                                        subject=name))
    for file, table in (("modules.alias.bin", aliases), ("modules.symbols.bin", symbols or {})):
        for name in sorted({name for names in table.values() for name in names} - tree.files.keys()):
            found.append(Diagnostic("stale-lookup", pointer(file), "leads to a module that is not staged", subject=name))
    for name, path in tree.files.items():
        if name not in dependencies:
            found.append(Diagnostic("missing-lookup", "/modules.dep.bin", "a staged module cannot be found by its name",
                                    subject=name))
            continue
        listed = {canonical(re.search(r"([^/]+)\.ko", item)[1])
                  for item in dependencies[name][0].partition(":")[2].split()}
        if not found:
            needed = set(closure(tree, [name]).names) - {name}
            if listed != needed:
                found.append(Diagnostic("stale-lookup", "/modules.dep.bin", f"names {', '.join(sorted(listed)) or 'nothing'}"
                                        f", but the module needs {', '.join(sorted(needed)) or 'nothing'}", subject=name))
            absent = [alias for alias in tree.module(name).info.get("alias", ())
                      if name not in aliases.get(canonical_alias(alias), ())]
            if absent:
                found.append(Diagnostic("missing-lookup", "/modules.alias.bin", f"{len(absent)} aliases of the module are "
                                        f"not in the index, such as {absent[0]}", subject=name))
    if found:
        raise Refusal(found)
    return {"modules": len(dependencies), "aliases": len(aliases), "symbols": len(symbols or {})}


def canonical_alias(alias: str) -> str:
    """depmod's binary index has underscores for hyphens, except between brackets."""
    return re.sub(r"\[[^]]*\]|-", lambda match: "_" if match[0] == "-" else match[0], alias)


def find_driver(aliases: Mapping[str, tuple[str, ...]], device: str) -> tuple[str, ...]:
    """The modules that an index gives for a device, as modprobe finds them."""
    return tuple(sorted({name for pattern, names in aliases.items() for name in names
                         if fnmatchcase(canonical_alias(device), pattern)}))


# Firmware.

def firmware_paths(release: str, name: str) -> list[str]:
    """Where the kernel looks for a firmware file, in its order. The name has to match exactly."""
    return [f"{FIRMWARE}/{folder}{name}{ending}" for ending in ("", ".zst", ".xz")
            for folder in (f"updates/{release}/", "updates/", f"{release}/", "")]


def firmware_ledger(release: str, modules: Closure, files: Mapping[str, bytes | str],
                    origins: Mapping[str, Mapping[str, str]], late: Iterable[str] = (),
                    absent: Mapping[tuple[str, str], str] | None = None) -> list[dict]:
    """Each firmware file that an early driver declares, with its origin, digest and review status.

    `files` are the places to look in, with content or digest; `origins` say which package a path belongs to.
    A name in `late` was called optional. That is refused here, because an early driver is its first user.
    `absent` has the reviewed reason why a driver, named with its file, is packed although nothing provides that file.
    """
    found, rows, absent = [], [], absent or {}
    declared = {(module.name, name) for module in modules.modules for name in module.info.get("firmware", ())}
    for driver, name in sorted(absent.keys() - declared):
        found.append(Diagnostic("stale-disposition", pointer(name), "no early driver asks for this file any more",
                                subject=name, related=(driver,)))
    for module in modules.modules:
        for name in module.info.get("firmware", ()):
            place = next((path for path in firmware_paths(release, name) if path in files), None)
            if name in late:
                found.append(Diagnostic("misclassified-firmware", pointer(name), "is listed as optional, but its first user "
                                        "is a driver that starts before the root", subject=name, related=(module.name,)))
            elif place is None and (module.name, name) in absent:
                rows.append({"name": name, "consumer": module.name, "path": None, "reason": absent[module.name, name]})
            elif place is None:
                stem = re.split(r"[-_.]", name.rsplit("/", 1)[-1])[0]
                similar = sorted(path for path in files if path.rsplit("/", 1)[-1].startswith(stem))[:3]
                found.append(Diagnostic("missing-firmware", pointer(name), "no file has exactly this name"
                                        + (f"; {', '.join(similar)} does not count" if similar else ""),
                                        subject=name, related=(module.name,)))
            elif place not in origins:
                found.append(Diagnostic("unknown-origin", pointer(place), "no package owns this file", subject=name,
                                        related=(module.name,)))
            else:
                data = files[place]
                rows.append({"name": name, "consumer": module.name, "path": place,
                             "digest": data if isinstance(data, str) else sha256(data), **origins[place]})
    if found:
        raise Refusal(found)
    return rows


def transition(before: Closure, after: Closure) -> dict:
    """What changes in the early modules and their firmware from one kernel build to another."""
    old, new = ({module.name: module for module in item.modules} for item in (before, after))
    firmware = [{name for module in item.modules for name in module.info.get("firmware", ())} for item in (before, after)]
    return {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()),
            "changed": sorted(name for name in old.keys() & new.keys() if old[name].unpacked != new[name].unpacked),
            "dependencies": {name: {"before": list(old[name].depends), "after": list(new[name].depends)}
                             for name in sorted(old.keys() & new.keys()) if old[name].depends != new[name].depends},
            "firmwareAdded": sorted(firmware[1] - firmware[0]), "firmwareRemoved": sorted(firmware[0] - firmware[1])}
