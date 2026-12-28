"""Follow each firmware from a finished ISO to the kernel, the initramfs and the packed root that it would start.

This reads files. It says where a boot loader would look and what lies there, never that anything starts.
"""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
import hashlib
import re
import struct
import subprocess
import tarfile
import tempfile

from . import contents, iso_layout, linkage
from .documents import Diagnostic, Refusal, parse_json, refuse, sha256
from .iso_layout import SECTOR
from .lock import Fields
from .targets import Row

MACHINES = {0x8664: "x86_64", 0x014C: "i386", 0xAA64: "aarch64"}
EFI_APPLICATION = 10
# The program that a loader's package brings for each firmware, before anything is assembled.
ASSETS = {"syslinux": "usr/lib/syslinux/bios/isolinux.bin", "systemd-boot": "usr/lib/systemd/boot/efi/systemd-bootx64.efi"}
UEFI_NAMES = {"x86_64": "/efi/boot/bootx64.efi"}
UEFI_ARCHITECTURES = {"x86_64": "x64"}  # as systemd-boot's entries spell it


# Boot programs.

def identify(data: bytes) -> tuple[str, str]:
    """The firmware and the processor that a boot program is for."""
    if data[:2] == b"MZ":
        # Read only bounded PE/COFF metadata, not a proof that the image can execute.
        unknown = "unknown", "unknown"
        if len(data) < 64:
            return unknown
        header, = struct.unpack_from("<I", data, 60)
        optional = header + 24  # PE signature and 20-byte COFF file header
        if header < 64 or optional > len(data) or data[header:header + 4] != b"PE\0\0":
            return unknown
        machine, = struct.unpack_from("<H", data, header + 4)
        size, = struct.unpack_from("<H", data, header + 20)
        if size < 2 or optional + size > len(data):
            return unknown
        magic, = struct.unpack_from("<H", data, optional)
        fixed = {0x10B: 96, 0x20B: 112}.get(magic)  # PE32 and PE32+ before data directories
        expected = {0x014C: 0x10B, 0x8664: 0x20B, 0xAA64: 0x20B}.get(machine, magic)
        if fixed is None or size < fixed or magic != expected:
            return unknown
        directories, = struct.unpack_from("<I", data, optional + fixed - 4)
        if directories > (size - fixed) // 8:
            return unknown
        subsystem, = struct.unpack_from("<H", data, optional + 68)
        if subsystem == EFI_APPLICATION:
            return "uefi", MACHINES.get(machine, f"machine {machine:#06x}")
    elif b"ISOLINUX " in data:
        return "bios", "x86_64"  # 16-bit code, which also starts a 64-bit kernel
    return "unknown", "unknown"


def check_asset(row: Row, data: bytes, name: str) -> dict:
    """Refuse a boot program that is not for the firmware and the processor of the row it would stand for."""
    firmware, machine = identify(data)
    if (firmware, machine) != (row.firmware, row.architecture):
        raise refuse("mismatched-loader", f"/{name.lstrip('/')}", f"is a program for {firmware} on {machine}, and the row "
                     f"needs {row.firmware} on {row.architecture}", subject=row.id, related=(firmware, machine))
    return {"row": row.id, "loader": row.loader, "asset": name, "firmware": firmware, "machine": machine,
            "digest": sha256(data)}


def packaged_asset(row: Row, package: Path) -> dict:
    """The same for the program in a loader's package, before a boot catalog is written."""
    wanted = ASSETS[row.loader]
    with subprocess.Popen(["zstd", "-dcq", "--", package], stdout=subprocess.PIPE) as process:
        with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
            data = next((archive.extractfile(member).read() for member in archive if member.name == wanted), None)
        process.stdout.read()
    if data is None:
        raise refuse("missing-loader-input", f"/{wanted}", f"is not in {package.name}", subject=row.id)
    return check_asset(row, data, wanted)


# The EFI system partition.

class Fat:
    """The files of a FAT file system, by their path in lower case, as a firmware compares them."""

    def __init__(self, read: Callable[[int, int], bytes]):
        self.read = read
        head = read(0, 512)
        size, self.per_cluster, reserved, copies, entries = struct.unpack_from("<HBHBH", head, 11)
        if head[510:512] != b"\x55\xaa" or size not in (512, 1024, 2048, 4096) or not self.per_cluster:
            raise refuse("not-a-fat", "/partition", "there is no FAT file system in the EFI system partition")
        short, long = struct.unpack_from("<H", head, 19)[0], struct.unpack_from("<I", head, 32)[0]
        table = struct.unpack_from("<H", head, 22)[0] or struct.unpack_from("<I", head, 36)[0]
        root = reserved + copies * table
        self.start = root + -(-entries * 32 // size)
        count = ((short or long) - self.start) // self.per_cluster
        self.bits = 12 if count < 4085 else 16 if count < 65525 else 32
        self.sector, self.count = size, count
        self.table = read(reserved * size, table * size)
        first = (self.chain(struct.unpack_from("<I", head, 44)[0]) if self.bits == 32
                 else read(root * size, entries * 32))
        self.files: dict[str, tuple[int, int]] = {}
        self.records: dict[str, tuple[int, bytes]] = {}  # where each directory entry lies, and its 32 bytes
        self.label = ""
        self.walk("", first, [(root * size, entries * 32)] if self.bits != 32
                  else self.extents(struct.unpack_from("<I", head, 44)[0]))

    def following(self, cluster: int) -> int:
        place = cluster * self.bits // 8
        value = int.from_bytes(self.table[place:place + (4 if self.bits == 32 else 2)], "little")
        if self.bits == 12:
            return value >> 4 if cluster % 2 else value & 0xFFF
        return value & 0x0FFFFFFF

    def extents(self, cluster: int) -> list[tuple[int, int]]:
        """Where the clusters of a chain lie in the partition: a place and a length for each run of them."""
        rows, size, seen = [], self.per_cluster * self.sector, 0
        while 2 <= cluster < self.count + 2 and seen <= self.count:
            place = self.start * self.sector + (cluster - 2) * size
            if rows and sum(rows[-1]) == place:
                rows[-1] = (rows[-1][0], rows[-1][1] + size)
            else:
                rows.append((place, size))
            cluster, seen = self.following(cluster), seen + 1
        return rows

    def chain(self, cluster: int, length: int | None = None) -> bytes:
        whole = b"".join(self.read(*place) for place in self.extents(cluster))
        if length is not None and len(whole) < length:
            raise refuse("damaged-fat", "/partition", "a file ends before its length")
        return whole if length is None else whole[:length]

    def walk(self, parent: str, directory: bytes, places: list[tuple[int, int]]) -> None:
        long, offsets = "", [start + at for start, length in places for at in range(0, length, 32)]
        for place in range(0, len(directory) - 31, 32):
            row = directory[place:place + 32]
            if row[0] == 0:
                break
            if row[0] == 0xE5:
                long = ""
                continue
            if row[11] == 0x0F:  # a part of a long name; the parts come last to first
                long = (row[1:11] + row[14:26] + row[28:32]).decode("utf-16-le", "replace").partition("\0")[0] + long
                continue
            stem, ending = row[:8].decode("latin-1").rstrip(), row[8:11].decode("latin-1").rstrip()
            name, long = (long or (f"{stem}.{ending}" if ending else stem)).lower(), ""
            self.records[f"{parent}/{name}"] = (offsets[place // 32], row)
            if row[11] & 8:
                self.label = row[:11].decode("latin-1").rstrip()
                continue
            if name in (".", ".."):
                continue
            cluster = struct.unpack_from("<H", row, 20)[0] << 16 | struct.unpack_from("<H", row, 26)[0]
            if row[11] & 16:
                self.walk(f"{parent}/{name}", self.chain(cluster), self.extents(cluster))
            else:
                self.files[f"{parent}/{name}"] = (cluster, struct.unpack_from("<I", row, 28)[0])

    def content(self, name: str) -> bytes | None:
        place = self.files.get(name.lower())
        return None if place is None else self.chain(*place)

    def starts_with(self, name: str, text: bytes) -> bool:
        """The same as for the content, without reading all of a large file."""
        rows = self.extents(self.files[name][0])
        return bool(rows) and self.read(rows[0][0], len(text)) == text

    def fields(self) -> list[tuple[int, int, str]]:
        """Each field that the makers of the file system generate: its place, its length and its name."""
        serial = 67 if self.bits == 32 else 39
        rows = [(serial, 4, "volume serial number"), (serial + 4, 11, "label in the boot sector")]
        if self.bits == 32:  # with a copy of the boot sector
            copy = struct.unpack("<H", self.read(50, 2))[0] * self.sector
            rows += [(copy + at, size, f"{name}, in the copy of the boot sector") for at, size, name in tuple(rows)]
        for name, (place, _) in self.records.items():
            rows += [(place + at, size, f"{field} of {name}") for at, size, field in (
                (0, 11, "name"), (13, 5, "creation time"), (18, 2, "access date"), (22, 4, "write time"),
                (26, 2, "first cluster"), (28, 4, "length"))]
        return sorted(rows)

    def owner(self, offset: int) -> tuple[int, int, str]:
        """The field, the file or the area that a byte of the partition belongs to."""
        for start, size, name in self.fields():
            if start <= offset < start + size:
                return start, size, name
        for name, (cluster, _) in self.files.items():
            for start, size in self.extents(cluster):
                if start <= offset < start + size:
                    return start, size, f"content of {name}"
        return offset, 1, "allocation table" if offset < self.start * self.sector else "unused space or another field"

    def generated(self) -> dict:
        """What no file decides: the number of the volume, its label and every time in its directories."""
        times = {self.moment(row[at + 2:at + 4], row[at:at + 2]) for _, row in self.records.values() for at in (14, 22)}
        times |= {self.moment(row[18:20], b"\0\0") for _, row in self.records.values()}
        return {"serial": self.read(67 if self.bits == 32 else 39, 4)[::-1].hex(), "label": self.label,
                "times": sorted(times - {None})}

    @staticmethod
    def moment(date: bytes, time: bytes) -> str | None:
        day, second = int.from_bytes(date, "little"), int.from_bytes(time, "little")
        return day and (f"{1980 + (day >> 9)}-{day >> 5 & 15:02}-{day & 31:02} "
                        f"{second >> 11:02}:{second >> 5 & 63:02}:{(second & 31) * 2:02}") or None


def fat_of(image: Path, start: int = 0) -> Fat:
    """The EFI system partition as a file of its own, or at its place in a medium."""
    def read(offset: int, length: int) -> bytes:
        with image.open("rb") as stream:
            stream.seek(start + offset)
            return stream.read(length)
    return Fat(read)


def compare_partitions(first: Path, second: Path) -> dict:
    """Two EFI system partitions that should be the same: their digests, what was generated, and the first difference."""
    digests, found, offset = [hashlib.sha256(), hashlib.sha256()], None, 0
    with first.open("rb") as one, second.open("rb") as other:
        while True:
            blocks = one.read(1 << 20), other.read(1 << 20)
            for digest, block in zip(digests, blocks):
                digest.update(block)
            if found is None and blocks[0] != blocks[1]:
                shorter = min(map(len, blocks))
                found = offset + next((at for at in range(shorter) if blocks[0][at] != blocks[1][at]), shorter)
            if not any(blocks):
                break
            offset += 1 << 20
    result = {"digests": [f"sha256:{digest.hexdigest()}" for digest in digests], "sameBytes": found is None,
              "bytes": [first.stat().st_size, second.stat().st_size],
              "generated": [fat_of(first).generated(), fat_of(second).generated()], "first": None}
    if found is not None:
        start, size, name = fat_of(first).owner(found)
        values = []
        for image in (first, second):
            with image.open("rb") as stream:
                stream.seek(start)
                values.append(stream.read(min(size, 16)).hex())
        result["first"] = {"offset": found, "field": name, "start": start, "values": values}
    return result


# Boot entries.

@dataclass(frozen=True)
class Entry:
    label: str
    kernel: str
    initramfs: tuple[str, ...]
    options: str
    modules: tuple[str, ...] = ()  # what the loader itself loads
    architecture: str | None = None
    others: tuple[str, ...] = ()  # lines of the entry that nothing here follows

    def values(self, name: str) -> list[str]:
        return re.findall(rf"(?:^|\s){name}=(\S+)", self.options)


def syslinux_entries(text: str) -> list[Entry]:
    """The entries of a syslinux.cfg, as far as Ferox uses its language."""
    modules, rows = [], []
    for line in text.splitlines():
        word, _, rest = line.strip().partition(" ")
        word, rest = word.upper(), rest.strip()
        if word == "UI":
            modules.append(rest.split()[0])
        elif word == "LABEL":
            rows.append({"label": rest})
        elif rows and word in ("LINUX", "KERNEL", "INITRD", "APPEND"):
            rows[-1][word] = rest
        elif word in ("INCLUDE", "CONFIG"):
            raise refuse("unread-configuration", "/entries", f"{word} is not followed here", subject=rest)
    return [Entry(row["label"], row.get("LINUX", row.get("KERNEL", "")), tuple(row.get("INITRD", "").split(",")),
                  row.get("APPEND", ""), tuple(modules)) for row in rows]


ENTRY_WORDS = {"MENU LABEL", "LINUX", "INITRD", "APPEND"}


def syslinux_settings(text: str) -> dict[str, list[str]]:
    """Every line of a syslinux.cfg that is no part of an entry, wherever it stands.

    The loader obeys a setting also after the first LABEL. A line that says a second time what an entry already says counts
    as a setting too, so that no line is passed over.
    """
    found: dict[str, list[str]] = {}
    entry: set[str] | None = None  # what the present entry has said
    for line in text.splitlines():
        word, _, rest = line.strip().partition(" ")
        word = word.upper()
        if word == "LABEL":
            entry = set()
            continue
        if word == "MENU":
            second, _, rest = rest.strip().partition(" ")
            word = f"MENU {second.upper()}"
        part = "LINUX" if word == "KERNEL" else word
        if entry is not None and part in ENTRY_WORDS and part not in entry:
            entry.add(part)
        elif word and not word.startswith("#"):
            found.setdefault(word, []).append(rest.strip())
    return found


def systemd_settings(text: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        word, _, rest = line.strip().partition(" ")
        if word and not word.startswith("#"):
            found.setdefault(word, []).append(rest.strip())
    return found


def systemd_entry(name: str, text: str) -> Entry:
    rows = systemd_settings(text)
    once, often = ("title", "sort-key", "architecture", "linux"), ("initrd", "options")
    others = [f"{word} {value}".strip() for word, values in rows.items() if word not in often
              for value in values[word in once:]]
    return Entry(name, rows.get("linux", [""])[0], tuple(rows.get("initrd", [""])), " ".join(rows.get("options", [])),
                 architecture=rows.get("architecture", [None])[0], others=tuple(others))


# From the firmware to the files.

@dataclass
class Medium:
    """A finished ISO: its files, where they lie, and its boot catalog."""
    iso: Path
    files: Mapping[str, Mapping[str, int]]
    catalog: list[dict]
    partitions: list[dict]
    identity: str

    @classmethod
    def open(cls, iso: Path) -> "Medium":
        return cls(iso, iso_layout.files(iso)[0], iso_layout.boot_catalog(iso),
                   iso_layout.inspect(iso)["partitions"], contents.identity_of(contents.volume(iso)))

    def part(self, start: int, length: int) -> bytes:
        with self.iso.open("rb") as stream:
            stream.seek(start)
            return stream.read(length)

    def content(self, name: str) -> bytes | None:
        place = self.files.get(name)
        return None if place is None else self.part(place["start"], place["bytes"])

    def entry(self, row: Row) -> dict:
        """The one boot catalog entry of a row, if it lies inside the medium."""
        found = [entry for entry in self.catalog if entry["platform"] == row.firmware]
        if len(found) != 1 or not found[0]["bootable"] or found[0]["emulation"]:
            raise refuse("missing-boot-entry", "/catalog", f"has {len(found)} entries for {row.firmware}, and exactly one "
                         "without emulation is needed", subject=row.id)
        entry, size = found[0], self.iso.stat().st_size
        start, end = entry["sector"] * SECTOR, entry["sector"] * SECTOR + entry["loadSectors"] * 512
        if not start or end > size:
            raise refuse("outside-medium", "/catalog", f"the loader of {row.id} would be at {start} to {end}, and the medium "
                         f"has {size} bytes", subject=row.id)
        return entry


def loader_modules(medium: Medium, folder: str, wanted: Iterable[str]) -> tuple[str, ...]:
    """The second half of ISOLINUX, what its menu names, and every library that these need."""
    waiting, found = ["ldlinux.c32", *wanted], []
    while waiting:
        module = waiting.pop(0)
        name = module if module.startswith("/") else f"{folder}/{module}"
        if name in found:
            continue
        found.append(name)
        if data := medium.content(name):
            if data[:4] != b"\x7fELF":
                raise refuse("damaged-module", name, "is no module of the loader")
            with tempfile.NamedTemporaryFile() as copy:
                copy.write(data)
                copy.flush()
                waiting += linkage.read_dynamic(Path(copy.name)).needed
    return tuple(found)


def bios_route(medium: Medium, row: Row) -> tuple[dict, list[Entry], Callable[[str], bytes | None], dict]:
    entry = medium.entry(row)
    start = entry["sector"] * SECTOR
    name = next((name for name, place in medium.files.items() if place["start"] == start and place["bytes"]), None)
    if name is None:
        raise refuse("unknown-loader", "/catalog", f"no file of the medium starts at {start}", subject=row.id)
    data = medium.content(name)
    asset = check_asset(row, data, name)
    # ISOLINUX finds itself through this table, which the ISO writer puts into its first sector.
    table = struct.unpack_from("<IIII", data, 8)
    padded = data[64:] + bytes(-len(data) % 4)
    checksum = sum(struct.unpack(f"<{len(padded) // 4}I", padded)) & 0xFFFFFFFF
    if table != (16, entry["sector"], len(data), checksum):
        raise refuse("stale-loader-table", name, f"says {table}, not {(16, entry['sector'], len(data), checksum)}",
                     subject=row.id)
    folder = name.rpartition("/")[0]
    text = medium.content(f"{folder}/syslinux.cfg")
    if text is None:
        raise refuse("broken-reference", f"{folder}/syslinux.cfg", "the loader finds no configuration", subject=row.id)
    entries = [Entry(item.label, item.kernel, item.initramfs, item.options, loader_modules(medium, folder, item.modules))
               for item in syslinux_entries(text.decode("utf-8", "replace"))]
    return asset | {"sector": entry["sector"], "loadSectors": entry["loadSectors"], "bytes": len(data)}, entries, medium.content, \
        syslinux_settings(text.decode("utf-8", "replace"))


def fallback_loader(fat: Fat, row: Row) -> tuple[str, bytes]:
    """The program that UEFI starts from a medium it has never seen. It is found by its one name for the processor.

    Another loader in the partition does not help: only a computer with a boot variable for it would start it.
    """
    name = UEFI_NAMES[row.architecture]
    data = fat.content(name)
    if data is None:
        others = tuple(path for path in sorted(fat.files) if path.endswith(".efi")
                       and identify(fat.content(path)) == (row.firmware, row.architecture))
        raise refuse("no-fallback-loader", name, "is not in the EFI system partition, and a computer without a boot variable "
                     "for this medium starts nothing else", subject=row.id, related=others)
    return name, data


def uefi_route(medium: Medium, row: Row) -> tuple[dict, list[Entry], Callable[[str], bytes | None], dict]:
    entry = medium.entry(row)
    start = entry["sector"] * SECTOR
    part = next((item for item in medium.partitions if item["efiSystem"] and item["start"] == start), None)
    if part and start + part["bytes"] > medium.iso.stat().st_size:
        raise refuse("outside-medium", "/partition", "the EFI system partition ends after the medium", subject=row.id)
    if part is None:
        place = next((name for name, item in medium.files.items() if item["start"] == start and item["bytes"]), f"byte {start}")
        raise refuse("unknown-loader", "/catalog", f"leads to {place}, not to the EFI system partition", subject=row.id,
                     related=(place,))
    fat = fat_of(medium.iso, start)
    name, data = fallback_loader(fat, row)
    asset = check_asset(row, data, name)
    entries = [systemd_entry(path.rpartition("/")[2], fat.content(path).decode("utf-8", "replace"))
               for path in sorted(fat.files) if re.fullmatch(r"/loader/entries/[^/]+\.conf", path)]
    if foreign := [item for item in entries if item.architecture not in (None, UEFI_ARCHITECTURES[row.architecture])]:
        raise Refusal([Diagnostic("mismatched-entry", f"/loader/entries/{item.label}", f"is for {item.architecture}, and the "
                                  f"row is for {row.architecture}", subject=row.id) for item in foreign])
    return asset | {"sector": entry["sector"], "partition": part["number"], "bytes": len(data)}, entries, fat.content, \
        systemd_settings((fat.content("/loader/loader.conf") or b"").decode("utf-8", "replace"))


ROUTES = {"bios": bios_route, "uefi": uefi_route}


def resolve(medium: Medium, row: Row, entry: Entry, content: Callable[[str], bytes | None]) -> dict:
    """What one boot entry leads to. Each file it names has to be there, and it has to look for this medium."""
    found, files = [], {}
    for name in (*entry.modules, entry.kernel, *entry.initramfs):
        data = content(name) if name else None
        if data:
            files[name] = sha256(data)
        else:
            found.append(Diagnostic("broken-reference", name or "/", f"the entry {entry.label} needs it, and it is "
                                    f"{'absent' if data is None else 'empty'}", subject=row.id))
    if entry.kernel in files and identify(content(entry.kernel)) != ("uefi", row.architecture):
        found.append(Diagnostic("mismatched-kernel", entry.kernel, f"is no kernel for {row.architecture}", subject=row.id))
    values = {name: entry.values(name) for name in ("archisosearchuuid", "archisobasedir", "ferox.image")}
    found += [Diagnostic("repeated-parameter", f"/entries/{entry.label}", f"names {len(given)} values for {name}",
                         subject=row.id, related=tuple(given)) for name, given in values.items() if len(given) > 1]
    identity, base, image = (given[-1] if given else None for given in values.values())  # /init takes the last one, too
    if identity != medium.identity:
        found.append(Diagnostic("stale-identity", f"/entries/{entry.label}", f"looks for the medium {identity}, and this one is "
                                f"{medium.identity}", subject=row.id, related=(str(identity),)))
    if image is None or not re.fullmatch("[0-9a-f]{64}", image):
        found.append(Diagnostic("missing-image", f"/entries/{entry.label}", "does not say which image its root belongs to",
                                subject=row.id))
    root = f"/{base}/{row.architecture}/airootfs.sfs"
    if root not in medium.files:
        found.append(Diagnostic("broken-reference", root, f"the entry {entry.label} needs this root", subject=row.id))
    if found:
        raise Refusal(found)
    return {"label": entry.label, "kernel": {"path": entry.kernel, "digest": files[entry.kernel]},
            "initramfs": [{"path": name, "digest": files[name]} for name in entry.initramfs],
            "modules": {name: files[name] for name in entry.modules}, "medium": identity, "root": root, "image": image,
            "consoles": re.findall(r"\bconsole=(\S+)", entry.options)}


def root_record(medium: Medium, root: str, image: str) -> str:
    """The digest of the packed root. It and the image have to be the ones that the start compares with this record."""
    name = root.removesuffix(".sfs") + ".sha512"
    written = medium.content(name)
    if not written:
        raise refuse("missing-record", name, "the start needs this digest of the packed root", subject=root)
    if (named := re.findall(rb"^# image (.*)$", written, re.MULTILINE)) != [image.encode()]:
        raise refuse("other-image", name, "names another image than the boot entries, so the start would stop", subject=root,
                     related=tuple(item.decode("utf-8", "replace") for item in named))
    place = medium.files[root]
    with medium.iso.open("rb") as stream:
        stream.seek(place["start"])
        left, digest = place["bytes"], hashlib.sha512()
        while block := stream.read(min(left, 1 << 20)):
            digest.update(block)
            left -= len(block)
    if written.split()[0] != digest.hexdigest().encode():
        raise refuse("wrong-record", name, "is the digest of another root, so the start would stop", subject=root)
    return f"sha512:{digest.hexdigest()}"


def follow(medium: Medium, rows: Iterable[Row]) -> dict:
    """Follow every included row, and refuse when two of them would start different things."""
    rows, routes = tuple(rows), {}
    if stray := {entry["platform"] for entry in medium.catalog} - {row.firmware for row in rows}:
        raise refuse("unplanned-route", "/catalog", f"has an entry for {', '.join(sorted(stray))}, which no row includes",
                     related=tuple(sorted(stray)))
    for row in rows:
        loader, entries, content, _ = ROUTES[row.firmware](medium, row)
        if not entries:
            raise refuse("broken-reference", "/entries", "the loader has no entry", subject=row.id)
        routes[row.id] = {"loader": loader, "entries": [resolve(medium, row, entry, content) for entry in entries]}
    started = {(entry["kernel"]["digest"], tuple(item["digest"] for item in entry["initramfs"]), entry["root"], entry["medium"], entry["image"]):
               f"{row} ({entry['label']})" for row, route in routes.items() for entry in route["entries"]}
    if len(started) > 1:
        raise refuse("diverging-routes", "/entries", f"{' and '.join(started.values())} start different kernels, initramfs "
                     "files or roots", subject="payload", related=tuple(started.values()))
    (kernel, initramfs, root, identity, image), = started
    return {"routes": routes, "shared": {"kernel": kernel, "initramfs": list(initramfs), "root": root,
                                          "rootDigest": root_record(medium, root, image), "medium": identity, "image": image},
            "started": "nothing: only a boot test shows a start"}


# The review of a finished medium: the approved routes, the same root for all, and every way to present the file.

KIND = "ferox-boot-routes"
SQUASHFS = b"hsqs"
PLACEHOLDERS = {"%ARCHISO_UUID%": "archisosearchuuid", "%FEROX_IMAGE%": "ferox.image"}
BOOT_CODE = "isohdpfx.bin"
POINTER = 432  # Where xorriso tells the boot code the loader's place, in sectors of 512 bytes. The code ends there.


def read_policy(data: bytes) -> dict:
    """image/boot-routes.json: which transports count, and each setting that a loader may have or a kernel may get."""
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "kind schemaVersion transports shared only")
    if top.value.get("kind") != KIND or top.value.get("schemaVersion") != 1:
        raise refuse("unknown-kind", "/kind", f"must be {KIND!r}, version 1")
    for name, row in (top.value.get("transports") or {}).items():
        fields = Fields(found, row, ("transports", name), "status reason")
        fields.text("status", choices=("included", "excluded"))
        fields.text("reason")
    groups = [("shared", top.value.get("shared") or {})]
    groups += [(f"only/{row}", settings) for row, settings in (top.value.get("only") or {}).items()]
    for group, settings in groups:
        for name, row in settings.items():
            fields = Fields(found, row, (*group.split("/"), name), "values reason")
            fields.text("reason")
            if not isinstance(values := fields.value.get("values"), list) or not all(isinstance(value, str) for value in values):
                fields.wrong("wrong-type", "values", "must be a list of texts")
    if found:
        raise Refusal(found)
    return top.value


def parameters(options: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for word in options.split():
        name, _, value = word.partition("=")
        found.setdefault(name, []).append(value)
    return found


def option_delta(routes: Mapping[str, tuple], policy: Mapping) -> tuple[dict, list[Diagnostic]]:
    """What the loaders are told, against the approved map: what is the same for all, and what only one of them has.

    A parameter of the kernel has to be the same for every firmware, unless the map gives it to one row alone. The two
    identities differ from medium to medium, so they are only compared with each other here.
    """
    found, shared, only = [], {}, {}
    for row, (_, entries, _, settings) in routes.items():
        allowed = policy["only"].get(row, {})
        for name in sorted({*settings, *allowed}):
            values = settings.get(name)
            if name in allowed and values == allowed[name]["values"]:
                only.setdefault(row, {})[name] = {"values": values, "reason": allowed[name]["reason"]}
            else:
                found.append(Diagnostic("unapproved-option", "/loader", f"{name} is {values}, and the map has "
                                        f"{allowed.get(name, {}).get('values')}", subject=row,
                                        related=tuple(f"{name} {value}".strip() for value in values or ())))
        for entry in entries:
            if entry.others:
                found.append(Diagnostic("unapproved-option", f"/entries/{entry.label}", "has lines that nothing here follows",
                                        subject=row, related=entry.others))
            given = parameters(entry.options)
            for name in sorted({*given, *policy["shared"]}):
                values, wanted = given.get(name), policy["shared"].get(name, {}).get("values")
                if wanted and wanted[0] in PLACEHOLDERS:
                    wanted = shared.get(name, values)
                if values is None or values != wanted:
                    found.append(Diagnostic("unapproved-option", f"/entries/{entry.label}", f"{name} is {values}, and the map has "
                                            f"{wanted}", subject=row, related=tuple(f"{name}={value}" for value in values or ())))
                else:
                    shared[name] = values
    return {"shared": shared, "only": only}, found


def packed_roots(medium: Medium, rows: Iterable[Row], routes: Mapping[str, tuple], policy: Mapping) -> tuple[dict, list[Diagnostic]]:
    """Every packed root on the medium and in its EFI partition, by content. There may be one, for all entries."""
    roots = {name: digest for name, place in medium.files.items()
             if medium.part(place["start"], 4) == SQUASHFS and (digest := contents.digest_of(medium.iso, place))}
    wanted, base = {}, policy["shared"]["archisobasedir"]["values"][0]
    planned = [f"/{base}/{row.architecture}/airootfs.sfs" for row in rows][0]
    for item in rows:
        row, (loader, entries, _, _) = item.id, routes[item.id]
        fat = fat_of(medium.iso, loader["sector"] * SECTOR) if "partition" in loader else None
        for name in fat.files if fat else ():
            if fat.starts_with(name, SQUASHFS):
                roots[f"partition{name}"] = sha256(fat.content(name))
        for entry in entries:
            directory = (parameters(entry.options).get("archisobasedir") or [""])[-1]
            name = f"/{directory}/{item.architecture}/airootfs.sfs"
            wanted.setdefault(name, []).append(f"{row} ({entry.label})")
            if fat:  # what lies beside the kernel of this loader could be taken for its root
                wanted.setdefault(f"partition{name}", []).append(f"{row} ({entry.label})")
    found = [Diagnostic("duplicate-root" if digest == roots.get(planned) else "alternate-root", name,
                        f"has {digest}, and the one root of all entries is {planned} with {roots.get(planned)}",
                        subject=", ".join(wanted.get(name, ())) or None, related=(digest, str(roots.get(planned))))
             for name, digest in roots.items() if name != planned]
    return {"base": planned, "roots": [{"path": name, "digest": digest, "entries": wanted.get(name, [])}
                                       for name, digest in roots.items()]}, found


def removable_bios(medium: Medium, row: Row, loader: Mapping) -> dict:
    """How a BIOS starts the same file from a USB drive: it runs the first sector, and that loads ISOLINUX by its place."""
    first, name = medium.part(0, 512), f"{loader['asset'].rpartition('/')[0]}/{BOOT_CODE}"
    code = medium.content(name)
    if first[510:] != b"\x55\xaa" or not any(first[:POINTER]):
        return {"status": "unverified", "reason": "the first sector has no boot code, so only an optical disc starts"}
    if not code or first[:min(len(code), POINTER)] != code[:POINTER]:
        return {"status": "unverified", "reason": f"the boot code in the first sector is not that of {name}"}
    place, = struct.unpack_from("<Q", first, POINTER)
    if place != loader["sector"] * SECTOR // 512:
        raise refuse("stale-boot-code", "/first-sector", f"loads sector {place}, and the loader is at "
                     f"{loader['sector'] * SECTOR // 512}", subject=row.id)
    return {"status": "resolved", "bootCode": {"path": name, "digest": sha256(code)}, "loader": loader["asset"],
            "start": place * 512}


def removable_uefi(medium: Medium, row: Row, loader: Mapping) -> dict:
    """And UEFI: it opens the EFI system partition from the partition table, and looks for the one name of its processor."""
    part = next((item for item in medium.partitions if item["efiSystem"]), None)
    if part is None:
        return {"status": "unverified", "reason": "no partition table names an EFI system partition"}
    name, data = fallback_loader(fat_of(medium.iso, part["start"]), row)
    return {"status": "resolved", "partition": {key: part[key] for key in ("table", "number", "start", "bytes")}, "loader": name,
            "digest": sha256(data)}


def transport(medium: Medium, row: Row, loader: Mapping, name: str, policy: Mapping) -> dict:
    """How one firmware would find its loader when the file is presented in one way."""
    rule = policy["transports"].get(name)
    if rule is None or rule["status"] == "excluded":
        raise refuse("excluded-transport", f"/transports/{name}", rule["reason"] if rule else "nobody declared this transport",
                     subject=row.id, related=(name,))
    if name == "optical":
        return {"status": "resolved", "loader": loader["asset"], "start": loader["sector"] * SECTOR, "digest": loader["digest"]}
    return {"bios": removable_bios, "uefi": removable_uefi}[row.firmware](medium, row, loader)


def review(medium: Medium, rows: Iterable[Row], policy: Mapping) -> dict:
    """Everything that is asked about the ways into a finished medium. `follow` answers the first part of it."""
    rows = tuple(rows)
    routes = {row.id: ROUTES[row.firmware](medium, row) for row in rows}
    delta, found = option_delta(routes, policy)
    roots, others = packed_roots(medium, rows, routes, policy)
    if found + others:
        raise Refusal(found + others)
    report = follow(medium, rows)
    table = {row.id: {name: transport(medium, row, routes[row.id][0], name, policy)
                      for name, rule in policy["transports"].items() if rule["status"] == "included"} for row in rows}
    return report | {"options": delta, "payload": roots, "transports": table}


def check_transports(report: Mapping) -> None:
    """Every included way has to be there in an image that gets its name."""
    found = [Diagnostic("unverified-transport", f"/transports/{name}", way["reason"], subject=row)
             for row, ways in report["transports"].items() for name, way in ways.items() if way["status"] != "resolved"]
    if found:
        raise Refusal(found)
