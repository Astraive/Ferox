"""Read how an ISO file can be started, and refuse one that lacks an entry a planned target needs.

A computer reads an optical disc through the El Torito boot catalog, and the same file on a USB drive through its
partition tables. Each firmware needs its own entry in both.
"""
from pathlib import Path
import os
import struct
import uuid
import zlib

from .documents import Diagnostic, Refusal, refuse

SECTOR = 2048
PLATFORMS = {0x00: "bios", 0xEF: "uefi"}
EFI_SYSTEM = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
# What each firmware needs, by feature name. A missing one is reported by that name.
REQUIRED = {
    "bios": ("el-torito-bios", "mbr-boot-code"),
    "uefi": ("el-torito-uefi", "efi-system-partition"),
}


def descriptors(sector, name: str) -> tuple[bytes, int | None]:
    """The primary volume descriptor, and the sector of the boot catalog if the volume has one."""
    primary, catalog = None, None
    for number in range(16, 16 + 64):
        data = sector(number)
        if data[1:6] != b"CD001" or data[0] == 255:
            break
        if data[0] == 1:
            primary = data
        elif data[0] == 0 and data[7:39].rstrip(b"\0") == b"EL TORITO SPECIFICATION":
            catalog = int.from_bytes(data[0x47:0x4B], "little")
    if primary is None:
        raise refuse("not-an-iso", "/", "there is no ISO 9660 volume in this file", subject=name)
    return primary, catalog


def boot_catalog(iso: Path) -> list[dict]:
    """The entries of the boot catalog as they are written, with the sector that each one names."""
    with iso.open("rb") as stream:
        def sector(number: int) -> bytes:
            stream.seek(number * SECTOR)
            return stream.read(SECTOR)

        catalog = descriptors(sector, iso.name)[1]
        return read_catalog(sector(catalog)) if catalog else []


def inspect(iso: Path) -> dict:
    """Describe the boot catalog and the partition tables. Only the ISO file itself is read."""
    with iso.open("rb") as stream:
        def sector(number: int, count: int = 1) -> bytes:
            stream.seek(number * SECTOR)
            return stream.read(count * SECTOR)

        primary, catalog = descriptors(sector, iso.name)
        table = partitions(stream)
        entries = read_catalog(sector(catalog)) if catalog else []
        files = extents(sector, primary) if entries else {}
        for entry in entries:
            start = entry.pop("sector")
            part = next((item["number"] for item in table["partitions"] if item["start"] == start * SECTOR), None)
            entry["image"] = files.get(start) or (f"partition {part}" if part else "unnamed sectors")
    return {"catalog": entries, **table}


def read_catalog(data: bytes) -> list[dict]:
    if data[0] != 1 or data[30:32] != b"\x55\xaa" or sum(struct.unpack("<16H", data[:32])) & 0xFFFF:
        raise refuse("damaged-catalog", "/catalog", "the boot catalog does not start with a valid entry")

    def entry(offset: int, platform: int) -> dict:
        bootable, media = data[offset], data[offset + 1] & 0x0F
        return {"platform": PLATFORMS.get(platform, f"platform-{platform:#04x}"), "bootable": bootable == 0x88,
                "emulation": media != 0, "loadSectors": int.from_bytes(data[offset + 6:offset + 8], "little"),
                "sector": int.from_bytes(data[offset + 8:offset + 12], "little")}

    entries = [entry(32, data[1])]
    offset = 64
    while offset + 32 <= len(data) and data[offset] in (0x90, 0x91):
        platform, count = data[offset + 1], int.from_bytes(data[offset + 2:offset + 4], "little")
        for number in range(1, min(count, (len(data) - offset) // 32 - 1) + 1):
            entries.append(entry(offset + 32 * number, platform))
        if data[offset] == 0x91:
            break
        offset += 32 * (count + 1)
    return entries


def partitions(stream) -> dict:
    """The partitions a firmware would see. A GPT counts only when it is intact and the MBR announces it: hybrid
    ISO files often carry one that is meant to be ignored."""
    stream.seek(0)
    first, header = stream.read(512), stream.read(512)
    marked = first[510:512] == b"\x55\xaa"
    result = []
    for number in range(4 if marked else 0):
        kind, start, count = struct.unpack("<4xB3xII", first[446 + 16 * number:462 + 16 * number])
        if kind and count:
            result.append({"table": "mbr", "number": number + 1, "type": f"{kind:#04x}", "start": start * 512,
                           "bytes": count * 512, "efiSystem": kind == 0xEF})
    length = int.from_bytes(header[12:16], "little")
    intact = (header[:8] == b"EFI PART" and 92 <= length <= 512 and int.from_bytes(header[16:20], "little")
              == zlib.crc32(header[:16] + bytes(4) + header[20:length]))
    if intact and any(item["type"] == "0xee" for item in result):
        start, count, size = struct.unpack("<QII", header[72:88])
        stream.seek(start * 512)
        table = stream.read(min(count, 256) * size)
        for number in range(len(table) // size if size >= 128 else 0):
            row = table[number * size:(number + 1) * size]
            kind = uuid.UUID(bytes_le=row[:16])
            if kind.int:
                begin, end = struct.unpack("<QQ", row[32:48])
                result.append({"table": "gpt", "number": number + 1, "type": str(kind), "start": begin * 512,
                               "bytes": (end - begin + 1) * 512, "efiSystem": kind == EFI_SYSTEM})
    # Boot code is only what the BIOS runs; a table can stand there without any.
    return {"mbrBootCode": marked and any(first[:440]), "partitions": result}


def extents(sector, primary: bytes) -> dict[int, str]:
    """The files of the volume by the sector they start at, with the names of the plain ISO 9660 tree."""
    return {row["start"]: row["plain"] for row in walk(sector, primary) if not row["directory"]}


def files(iso: Path) -> tuple[dict[str, dict[str, int]], dict[str, str]]:
    """Where each file of the medium starts and how long it is, by the name that Linux shows, in the order of the names.

    Beside them, the times that the medium records for every file and directory, as they are written there.
    """
    with iso.open("rb") as stream:
        def sector(number: int, count: int = 1) -> bytes:
            stream.seek(number * SECTOR)
            return stream.read(count * SECTOR)

        rows: dict[str, dict] = {}
        for row in walk(sector, sector(16)):
            if row["name"] in rows:
                raise refuse("repeated-name", "/files", "the medium has two files of this name", subject=row["name"])
            rows[row["name"]] = row
    names = sorted(rows, key=lambda name: name.encode("utf-8", "surrogateescape"))
    return ({name: {"start": rows[name]["start"] * SECTOR, "bytes": rows[name]["bytes"]} for name in names
             if not rows[name]["directory"]}, {name: rows[name]["times"] for name in names})


def views(iso: Path) -> dict[str, dict[str, tuple[int, int]]]:
    """The files as each kind of reader sees them: the name there, and where the file starts and how long it is."""
    with iso.open("rb") as stream:
        def sector(number: int, count: int = 1) -> bytes:
            stream.seek(number * SECTOR)
            return stream.read(count * SECTOR)

        rows = [row for row in walk(sector, sector(16)) if not row["directory"]]
        # A name without an ending has an empty one there, which no reader shows.
        result = {"iso9660": {row["plain"].removesuffix("."): (row["start"], row["bytes"]) for row in rows},
                  "rockRidge": {row["name"]: (row["start"], row["bytes"]) for row in rows}}
        for number in range(17, 16 + 64):
            data = sector(number)
            if data[1:6] != b"CD001" or data[0] == 255:
                break
            if data[0] == 2 and data[88:91] in (b"%/@", b"%/C", b"%/E"):
                result["joliet"] = {row["plain"]: (row["start"], row["bytes"]) for row in walk(sector, data, "utf-16-be")
                                    if not row["directory"]}
    return result


def rock_ridge(area: bytes, sector) -> tuple[str | None, str]:
    """The long name and the times in a directory record's system use area (IEEE P1282 NM and TF, SUSP CE)."""
    name, times, offset, seen = b"", "", 0, False
    while offset + 4 <= len(area):
        kind, size = area[offset:offset + 2], area[offset + 2]
        if size < 4:
            break
        field = area[offset:offset + size]
        if kind == b"NM":
            name, seen = name + field[5:], True
        elif kind == b"TF":
            times += field[4:].hex()
        elif kind == b"CE":
            block, start, length = (int.from_bytes(field[at:at + 4], "little") for at in (4, 12, 20))
            area += sector(block)[start:start + length]
        offset += size
    return name.decode("utf-8", "surrogateescape") if seen else None, times


def walk(sector, primary: bytes, encoding: str = "ascii") -> list[dict]:
    """Each file and directory with its plain ISO 9660 path, its long path, its first sector, its length and its times."""
    result, waiting, seen = [], [("", "", primary[156:190])], set()
    while waiting:
        parent, long_parent, record = waiting.pop()
        start, length = int.from_bytes(record[2:6], "little"), int.from_bytes(record[10:14], "little")
        if start in seen:
            continue
        seen.add(start)
        data = sector(start, -(-length // SECTOR))
        offset = 0
        while offset < length:
            size = data[offset]
            if size == 0:  # records do not cross sectors
                offset = (offset // SECTOR + 1) * SECTOR
                continue
            item = data[offset:offset + size]
            offset += size
            name = item[33:33 + item[32]]
            if name in (b"\0", b"\1"):
                continue
            path = f"{parent}/{name.decode(encoding, 'replace').partition(';')[0]}"
            use = 33 + item[32] + (item[32] + 1) % 2
            long_name, times = rock_ridge(item[use:], sector)
            row = {"plain": path, "name": f"{long_parent}/{long_name or path.rpartition('/')[2]}",
                   "start": int.from_bytes(item[2:6], "little"), "bytes": int.from_bytes(item[10:14], "little"),
                   "times": f"{item[18:25].hex()} {times}".strip(), "directory": bool(item[25] & 2)}
            result.append(row)
            if row["directory"]:
                waiting.append((path, row["name"], item))
    return result


def representation(layout: dict, firmware: tuple[str, ...]) -> dict[str, object]:
    """Say how each entry that these firmwares need is present, or refuse with every missing one."""
    def catalog(platform):
        return next((entry for entry in layout["catalog"] if entry["platform"] == platform and entry["bootable"]
                     and not entry["emulation"]), None)

    features = {
        "el-torito-bios": catalog("bios"),
        "el-torito-uefi": catalog("uefi"),
        "mbr-boot-code": "boot code and signature in the first sector" if layout["mbrBootCode"] else None,
        "efi-system-partition": next((item for item in layout["partitions"] if item["efiSystem"]), None),
    }
    needed = [(name, feature) for name in firmware for feature in REQUIRED[name]]
    missing = [Diagnostic("missing-boot-entry", "/layout", f"{name} cannot start this file without it",
                          subject=feature) for name, feature in needed if features[feature] is None]
    if missing:
        raise Refusal(missing)
    return {feature: features[feature] for _, feature in needed}


def accept(written: Path, output: Path, firmware: tuple[str, ...]) -> dict:
    """Give a finished ISO its real name only when it has every entry. A reduced one is deleted."""
    try:
        result = representation(inspect(written), firmware)
    except Refusal:
        written.unlink()
        raise
    os.replace(written, output)
    return result
