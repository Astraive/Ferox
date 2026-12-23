"""A made-up kernel tree, root and initramfs for the early boot cases, in the real file formats and always byte for byte the same."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
import json
import stat
import struct
import tempfile

from ferox_image import early_boot, initramfs, kernel, modules
from ferox_image.documents import sha256
from ferox_image.initramfs import Archive, Member

FIXTURE = "tests/evidence/fixtures/early-boot-lab.json"
POLICY = "image/early-boot.json"
CONFIGURATION, REVIEW, BASELINE = (f"image/kernel/{name}" for name in ("config.x86_64", "review.json", "baseline.json"))
INPUTS = (FIXTURE, POLICY, CONFIGURATION, REVIEW, BASELINE)
LIMIT = ("The modules, programs and firmware are made up. What the real initramfs holds is in the receipts in "
         "tests/image/observed.")
TARGET = "x86_64-qemu-bios-kvm-optical"
UEFI = "x86_64-qemu-uefi-kvm-optical"


def zstd(data: bytes) -> bytes:
    """A zstd frame with stored blocks, so that no version of a compressor changes the bytes."""
    blocks = [data[start:start + 65536] for start in range(0, len(data), 65536)] or [b""]
    return b"\x28\xb5\x2f\xfd\xa0" + struct.pack("<I", len(data)) + b"".join(
        (len(block) << 3 | (number == len(blocks) - 1)).to_bytes(3, "little") + block
        for number, block in enumerate(blocks))


def module(info: Mapping[str, Iterable[str]]) -> bytes:
    """The smallest file that has the .modinfo section of a module."""
    text = b"".join(f"{key}={value}".encode() + b"\0" for key, values in info.items() for value in values)
    names = b"\0.modinfo\0.shstrtab\0"
    sections = b"".join(struct.pack("<IIQQQQIIQQ", name, kind, 0, 0, offset, size, 0, 0, 1, 0) for name, kind, offset, size in
                        ((0, 0, 0, 0), (1, 1, 64, len(text)), (10, 3, 64 + len(text), len(names))))
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HHIQQQIHHHHHH", 1, 62, 1, 0, 0, 64 + len(text) + len(names), 0, 64,
                                                             0, 0, 64, 3, 2)
    return header + text + names + sections


def program(needs: Iterable[str], library: bool = False, interpreter: str = "/lib64/ld-linux-x86-64.so.2") -> bytes:
    """A program or library with nothing but its loader and its list of libraries. It cannot run."""
    strings, offsets = b"\0", []
    for name in needs:
        offsets.append(len(strings))
        strings += name.encode() + b"\0"
    loader = interpreter.encode() + b"\0"
    count = 2 if library else 3
    start = 64 + 56 * count
    dynamic = start + len(strings) + len(loader) + 7 & ~7
    entries = b"".join(struct.pack("<QQ", tag, value) for tag, value in (
        *((1, offset) for offset in offsets), (5, start), (10, len(strings)), (0, 0)))
    size = dynamic + len(entries)
    segments = [(1, 0, size), (2, dynamic, len(entries))] + ([] if library else [(3, start + len(strings), len(loader))])
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HHIQQQIHHHHHH", 3, 62, 1, 0, 64, 0, 0, 64, 56, count, 64, 0, 0)
    table = b"".join(struct.pack("<IIQQQQQQ", kind, 4, offset, offset, offset, length, length, 1)
                     for kind, offset, length in segments)
    return (header + table + strings + loader).ljust(dynamic, b"\0") + entries


def index(entries: Mapping[str, Iterable[str]]) -> bytes:
    """depmod's binary index: one node for each character, and the values where a key ends."""
    data = bytearray(struct.pack(">III", 0xB007F457, 0x00020001, 0))

    def node(keys: dict[str, Iterable[str]]) -> int:
        children = {letter: node({key[1:]: value for key, value in keys.items() if key[:1] == letter})
                    for letter in sorted({key[0] for key in keys if key})}
        place, flags = len(data), 0
        if children:
            first, last = ord(min(children)), ord(max(children))
            data.extend(struct.pack(f">BB{last - first + 1}I", first, last,
                                    *(children.get(chr(letter), 0) for letter in range(first, last + 1))))
            flags |= 0x20000000
        if "" in keys:
            values = list(keys[""])
            data.extend(struct.pack(">I", len(values)) + b"".join(struct.pack(">I", 0) + value.encode() + b"\0" for value in values))
            flags |= 0x40000000
        return place | flags

    data[8:12] = struct.pack(">I", node(dict(entries)))
    return bytes(data)


def cpio(members: Iterable[Member]) -> bytes:
    result = b""
    for number, member in enumerate((*members, Member("TRAILER!!!", 0, 0, 0, 0, b"")), 1):
        name = member.name.encode() + b"\0"
        fields = (number, member.mode, member.uid, member.gid, 1, member.mtime, len(member.content), 0, 0, 0, 0, len(name), 0)
        result += b"070701" + "".join(f"{field:08x}" for field in fields).encode() + name
        result += bytes(-len(result) % 4) + member.content
        result += bytes(-len(result) % 4)
    return result


def archive(members: Mapping[str, Member]) -> Archive:
    """Through the real format and the real reader."""
    return initramfs.read_archive(zstd(cpio(members.values())))


def programs(members: Mapping[str, Member]) -> dict[str, dict]:
    content = archive(members)
    with tempfile.TemporaryDirectory() as directory:
        return initramfs.check_programs(content, initramfs.extract(content, Path(directory)))


@dataclass
class Lab:
    policy: early_boot.Policy
    review: kernel.KernelReview
    options: dict[str, str]
    build: kernel.Build
    data: dict
    files: dict[str, bytes]  # of the root
    packages: dict[str, str]  # the owner of each of them

    @property
    def base(self) -> str:
        return f"{modules.MODULES}/{self.data['release']}/"

    @property
    def tree(self) -> modules.Tree:
        return modules.select_tree(self.files, self.files.__getitem__, self.build)

    @property
    def required(self) -> dict[str, str]:
        return early_boot.early_modules(self.policy, self.review)

    @property
    def early(self) -> modules.Closure:
        return modules.closure(self.tree, self.required, self.build.vermagic)

    def lookup(self, names: Iterable[str]) -> dict[str, bytes]:
        """What depmod writes for these modules."""
        chosen = {name: self.tree.module(name) for name in names}
        aliases: dict[str, list[str]] = {}
        for name, item in chosen.items():
            for alias in item.info.get("alias", ()):
                aliases.setdefault(modules.canonical_alias(alias), []).append(name)
        needs = {name: [part.path for part in reversed(modules.closure(self.tree, [name]).modules) if part.name != name]
                 for name in chosen}
        return {"modules.dep.bin": index({name: [f"{item.path}: {' '.join(needs[name])}".strip()]
                                          for name, item in chosen.items()}),
                "modules.alias.bin": index(aliases), "modules.symbols.bin": index({})}

    def members(self, names: Iterable[str] | None = None, lookup: Mapping[str, bytes] | None = None) -> dict[str, Member]:
        """The entries of the initramfs. Without names it holds the early modules."""
        names = self.early.names if names is None else tuple(names)
        content = {name: self.files[item.get("source", name)] for part in ("scripts", "programs")
                   for name, item in self.data[part].items()}
        content |= {name: text.encode() for name, text in self.data["generated"].items()}
        content |= {name: text.encode() for name, text in self.data["firmware"].items() if name.startswith("kernel/")}
        content |= {self.base + self.tree.files[name]: self.files[self.base + self.tree.files[name]] for name in names}
        content |= {self.base + name: data for name, data in (self.lookup(names) if lookup is None else lookup).items()}
        started = {"init", "hooks/udev", "hooks/ferox-live", *self.data["programs"]}
        result = {name: Member(name, stat.S_IFREG | (0o755 if name in started else 0o644), 0, 0, 0, data)
                  for name, data in content.items()}
        result |= {name: Member(name, stat.S_IFLNK | 0o777, 0, 0, 0, target.encode())
                   for name, target in self.data["links"].items()}
        for name in {*self.policy.directories, *(parent.as_posix() for name in result for parent in Path(name).parents)} - {"."}:
            result[name] = Member(name, stat.S_IFDIR | 0o755, 0, 0, 0, b"")
        return dict(sorted(result.items()))

    def bill(self, members: Mapping[str, Member]) -> list[dict]:
        """The origin and consumer of every entry, against a root that holds the same files."""
        needs = self.required
        known = {self.base + item.path: ("linux 7.3.8.arch1-1", needs.get(item.name) or "needed by "
                                         + ", ".join(self.early.users[item.name])) for item in self.early.modules}
        known |= {item.name: (item.package, item.consumer) for item in self.policy.early_firmware}
        with tempfile.TemporaryDirectory() as directory:
            for name, data in self.files.items():
                (Path(directory) / name).parent.mkdir(parents=True, exist_ok=True)
                (Path(directory) / name).write_bytes(data)
            return initramfs.bill_of_materials(archive(members), self.policy.contents, known, Path(directory),
                                               programs(members), self.packages, self.policy.directories)

    def places(self, packed: Iterable[str] | None = None, options: Mapping[str, str] | None = None) -> early_boot.Places:
        """By default the initramfs holds the early modules. The root always holds all of them."""
        return early_boot.Places(self.options if options is None else options,
                                 frozenset(item.path for item in self.early.modules) if packed is None
                                 else frozenset(packed), frozenset(self.tree.files.values()))


def open_lab(work: Path) -> Lab:
    data = json.loads((work / "early-boot-lab.json").read_text(encoding="utf-8"))
    baseline = kernel.decode_baseline((work / "baseline.json").read_bytes())
    base = f"{modules.MODULES}/{data['release']}/"
    files = {base + name: zstd(module({**info, "name": [Path(name).name.partition(".")[0].replace("-", "_")],
                                       "vermagic": [baseline.build.vermagic]})) for name, info in data["modules"].items()}
    files[base + "modules.order"] = "".join(f"{name.removesuffix('.ko.zst')}.o\n" for name in data["modules"]).encode()
    files[base + "modules.builtin"] = "".join(f"{name}\n" for name in data["builtin"]).encode()
    files[base + "modules.builtin.modinfo"] = b"".join(
        f"{Path(name).stem.replace('-', '_')}.alias={alias}".encode() + b"\0"
        for name, aliases in data["builtin"].items() for alias in aliases)
    packages = dict.fromkeys(files, "linux 7.3.8.arch1-1")
    for name, item in data["scripts"].items():
        files[item["source"]] = item["text"].encode()
        packages[item["source"]] = "mkinitcpio 42.2-1"
    for name, item in data["programs"].items():
        files[item.get("source", name)] = program(item["needs"], item.get("library", False))
        packages[item.get("source", name)] = "example-programs 1-1"
    for name, text in data["firmware"].items():
        files[name] = text.encode()
        packages[name] = "example-firmware 1-1"
    return Lab(
        policy=early_boot.decode((work / "early-boot.json").read_bytes()),
        review=kernel.decode_review((work / "review.json").read_bytes()),
        options=kernel.bound_configuration(baseline, (work / "config.x86_64").read_bytes()),
        build=replace(baseline.build, moduleOrder=sha256(files[base + "modules.order"]),
                      builtinModules=sha256(files[base + "modules.builtin"])),
        data=data, files=files, packages=packages)
