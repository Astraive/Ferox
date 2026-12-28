"""The plan of a medium, before it is written: its identity, its files and their names, and where everything will lie.

And the same questions about the finished file, so that the two can be compared. See docs/architecture/image-medium.md.
"""
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
from pathlib import Path
import posixpath
import re

from . import boot_path, contents, iso_layout
from .acquire import file_digest
from .documents import Diagnostic, Refusal, canonical_bytes, refuse, sha256
from .iso_layout import SECTOR

MIB = 1 << 20
DAY = 24 * 60 * 60 * 100  # in hundredths of a second, the unit of a volume's times
ESP = "partition"  # the layout's word for the EFI system partition
# What is made after the identity, and holds it or a digest of something that does. None of it can be asked for one.
PRODUCTS = ("iso", "partition", "index", "contents", "receipt")
NOBODY = "nobody"


# --- The identity -------------------------------------------------------------------


def derive(record: Mapping[str, str], epoch: int) -> dict:
    """The identity of a medium, from the parts that decide what the build makes. The same record gives the same one.

    It has the form of a volume's date, because that is where a start looks for it: the day is that of the package
    snapshot, and the time of day is made of the record's digest. The finished file is no part of it: its digest is only
    known afterwards, and stays in the receipt outside. The whole digest of the record names the image: the boot entries and
    the record beside the packed root both have it.
    """
    if circular := sorted(set(record) & set(PRODUCTS)):
        raise Refusal(Diagnostic("circular-identity", f"/record/{name}", "is made after the identity and depends on it, so it "
                                 "cannot be a part of it; it belongs into the receipt", subject=name) for name in circular)
    if wrong := sorted(name for name, value in record.items() if not re.fullmatch(r"sha256:[0-9a-f]{64}", value)):
        raise refuse("unfixed-part", f"/record/{wrong[0]}", "every part of the record is a digest", subject=wrong[0])
    digest = sha256(canonical_bytes(dict(record)))
    part = int(digest.partition(":")[2], 16) % DAY
    moment = datetime.fromtimestamp(epoch - epoch % 86400, timezone.utc) + timedelta(milliseconds=10 * part)
    return {"identity": moment.strftime("%Y-%m-%d-%H-%M-%S-") + f"{part % 100:02}", "record": dict(sorted(record.items())),
            "image": digest.partition(":")[2], "recordDigest": digest, "day": epoch - epoch % 86400}


# --- Files and what they are for ------------------------------------------------------


def references(name: str, text: str) -> list[str]:
    """The kernel and initramfs files that a boot entry names."""
    if name.endswith(".cfg"):
        found = re.findall(r"^\s*(?:LINUX|KERNEL|INITRD)\s+(\S+)", text, re.MULTILINE | re.IGNORECASE)
    else:
        found = re.findall(r"^(?:linux|initrd|efi)\s+(\S+)", text, re.MULTILINE)
    return [path for value in found for path in value.split(",")]


def tree(directory: Path) -> dict[str, Path]:
    return {f"/{path.relative_to(directory).as_posix()}": path for path in sorted(directory.rglob("*")) if path.is_file()}


def asset_map(layout: Mapping, files: Mapping[str, Path], partition: Mapping[str, Path]) -> dict[str, dict]:
    """Every file of the medium and of its EFI partition with its owner and its consumer, before anything is written.

    A planned file that is absent stops the build by the consumer that would miss it. So does a boot entry whose kernel or
    initramfs is not beside it: the BIOS loader reads the medium, the UEFI loader only its partition, or the medium when
    somebody made it by copying the files.
    """
    rows, found = {}, []
    planned = {**{pattern: ("", row) for part in ("boot", "records") for pattern, row in layout[part].items()},
               layout["root"]["path"]: ("", layout["root"])}
    for place, names, plan in (("", files, planned), (ESP, partition, {name: (ESP, row) for name, row in layout[ESP].items()})):
        for name in names:
            pattern = next((pattern for pattern in plan if fnmatchcase(name, pattern)), None)
            if pattern is None:
                found.append(
                    Diagnostic("unplanned-file", f"{place}{name}", "image/media-layout.json does not name it", subject=name))
            else:
                rows[f"{place}{name}"] = {key: plan[pattern][1][key] for key in ("owner", "consumer")}
        # xorriso writes the boot catalog itself.
        found += [
            Diagnostic("unsatisfied-input", f"{place}{pattern}", f"is not there, and {row['consumer']} needs it", subject=pattern,
                       related=(row["consumer"],)) for pattern, (_, row) in plan.items()
            if row["owner"] != "xorriso" and not any(fnmatchcase(name, pattern) for name in names)
        ]
        for name, path in names.items():
            if re.fullmatch(r"/loader/entries/.+\.conf", name) or not place and name.endswith("/syslinux.cfg"):
                rows[f"{place}{name}"]["leadsTo"] = targets = references(name, path.read_text(encoding="utf-8"))
                found += [Diagnostic("unsatisfied-input", f"{place}{target}", f"is not there, and the entry {name} names it",
                                     subject=target, related=(f"{place}{name}",)) for target in targets if target not in names]
    if found:
        raise Refusal(found)
    return dict(sorted(rows.items()))


# --- Names --------------------------------------------------------------------------


def plain_name(name: str) -> str:
    """A name as ISO 9660 level 3 with full names has it: capitals, digits, "_" and one dot, 31 characters."""
    stem, dot, ending = re.sub(r"[^A-Z0-9_.]", "_", name.upper()).rpartition(".")
    return stem.replace(".", "_") + dot + ending


def joliet_name(name: str) -> str:
    return re.sub(r"[*/:;?\\]", "_", name)


# How each reader spells a name, how long it may be there, and which names it takes for one.
VIEWS = {
    "iso9660": (plain_name, 31, str),  # the BIOS boot loader
    "joliet": (joliet_name, 103, str.casefold),  # Windows
    "rockRidge": (str, 248, str),  # Linux
    "fat": (str, 255, str.casefold),  # UEFI
}


def spelled(name: str, view: str) -> str:
    return "/".join(VIEWS[view][0](part) for part in name.split("/"))


def check_names(names: Iterable[str], views: Iterable[str]) -> dict[str, dict[str, str]]:
    """How each reader sees every file and directory. Two names that one of them cannot tell apart are refused."""
    paths = {parent for name in names for parent in (name, *map(str, Path(name).parents)) if parent != "/"}
    result, found = {}, []
    for view in views:
        _, limit, fold = VIEWS[view]
        seen: dict[str, str] = {}
        result[view] = {name: spelled(name, view) for name in sorted(paths)}
        for name, spelling in result[view].items():
            first = seen.setdefault(fold(spelling), name)
            if first != name:
                found.append(Diagnostic("name-collision", name, f"is {spelling} for a reader of {view}, and so is {first}",
                                        subject=view, related=(first, name)))
            if len(posixpath.basename(spelling)) > limit:
                found.append(
                    Diagnostic("shortened-name", name, f"a reader of {view} sees at most {limit} characters", subject=view))
    if found:
        raise Refusal(found)
    return result


def compare_names(planned: Mapping[str, Mapping[str, str]], iso: Path) -> dict[str, int]:
    """Every reader of the finished medium has to find each planned file under its planned name, at the one place."""
    actual, found = iso_layout.views(iso), []
    for view, names in actual.items():
        for name, place in actual["rockRidge"].items():
            wanted = planned[view].get(name)
            if wanted is None or names.get(wanted) != place:
                found.append(Diagnostic("other-name", name, f"a reader of {view} does not find it as {wanted}", subject=view))
        if len(names) != len(actual["rockRidge"]):
            found.append(
                Diagnostic("other-tree", "/", f"{view} has {len(names)} files, not {len(actual['rockRidge'])}", subject=view))
    if found:
        raise Refusal(found)
    return {view: len(names) for view, names in actual.items()}


# --- Places --------------------------------------------------------------------------


def check_extents(regions: Iterable[Mapping], bound: int, shared: Mapping[frozenset, str] | None = None) -> list[dict]:
    """Sort the regions of a medium. Two of them may not have a byte in common, unless a reason is given for that pair."""
    rows, found, shared = sorted(regions, key=lambda row: (row["start"], row["end"], row["owner"])), [], shared or {}
    for number, row in enumerate(rows):
        if row["end"] > bound:
            found.append(
                Diagnostic("incomplete-extent", f"/{row['owner'].lstrip('/')}", f"goes from {row['start']} to {row['end']}, and "
                           f"the medium ends at {bound}", subject=row["owner"],
                           related=(str(row["start"]), str(row["end"]), str(bound))))
        for other in rows[number + 1:]:
            if other["start"] >= row["end"]:
                break
            if other["start"] == other["end"]:
                continue
            start, end = other["start"], min(row["end"], other["end"])
            if frozenset((row["owner"], other["owner"])) not in shared:
                found.append(
                    Diagnostic("overlapping-extents", "/regions", f"{row['owner']} and {other['owner']} both have the bytes "
                               f"{start} to {end}", subject=other["owner"], related=(row["owner"], str(start), str(end))))
    if found:
        raise Refusal(found)
    return [dict(row) for row in rows]


def plan_extents(files: Mapping[str, int], partition: int, blocks: int) -> list[dict]:
    """The regions of a medium that xorriso will write, from the sizes of its parts and from the size that it announces.

    The files follow the system area. The EFI partition comes after them at the last whole MiB that leaves room for it,
    and the rest is for the second partition table. A plan where the files reach into the partition is refused.
    """
    bound = blocks * SECTOR
    start = (bound - partition) // MIB * MIB
    data = 16 * SECTOR + sum(-(-size // SECTOR) for size in files.values()) * SECTOR
    return check_extents([
        {"owner": "boot code and partition table", "start": 0, "end": 16 * SECTOR},
        {"owner": "files", "start": 16 * SECTOR, "end": data},
        {"owner": "EFI system partition", "start": start, "end": start + partition},
        {"owner": "second partition table", "start": start + partition, "end": bound}], bound)


def extents(iso: Path) -> list[dict]:
    """The regions of a finished medium: every file, the partition, and what the boot catalog names inside of them."""
    files, _ = iso_layout.files(iso)
    layout, size = iso_layout.inspect(iso), iso.stat().st_size
    rows = [{"owner": "boot code and partition table", "start": 0, "end": 16 * SECTOR},
            *({"owner": name, "start": place["start"], "end": place["start"] + place["bytes"]} for name, place in files.items())]
    parts = [part for part in layout["partitions"] if part["efiSystem"]]
    rows += [{"owner": "EFI system partition", "start": part["start"], "end": part["start"] + part["bytes"]} for part in parts]
    tail = max((row["end"] for row in rows), default=0)
    rows.append({"owner": "second partition table", "start": min(tail, size), "end": size})
    shared = {}
    for entry in iso_layout.boot_catalog(iso):
        owner = f"{entry['platform']} boot image"
        start = entry["sector"] * SECTOR
        inside = next((row["owner"] for row in rows if row["start"] == start and row["end"] > start), "")
        rows.append({"owner": owner, "start": start, "end": start + entry["loadSectors"] * 512})
        shared[frozenset((owner, inside))] = "the boot catalog names the start of this file or partition"
    return check_extents(rows, size, shared)


def compare_extents(planned: Iterable[Mapping], actual: Iterable[Mapping]) -> dict[str, int]:
    """The finished medium against its plan: the partition where it was planned, and all files before it."""
    plan, real = ({row["owner"]: row for row in rows} for rows in (planned, actual))
    fixed = ("boot code and partition table", "EFI system partition", "second partition table")
    found = [Diagnostic("moved-extent", "/regions", f"is {real.get(owner)}, not {plan[owner]}", subject=owner)
             for owner in fixed if real.get(owner) != plan[owner]]
    limit = plan["EFI system partition"]["start"]
    found += [Diagnostic("moved-extent", "/regions", f"ends at {row['end']}, after the start of the partition", subject=owner)
              for owner, row in real.items() if owner.startswith("/") and row["end"] > limit]
    if found:
        raise Refusal(found)
    return {"regions": len(real), "bytes": plan["second partition table"]["end"]}


# --- The EFI system partition --------------------------------------------------------------


def partition_inventory(image: Path, staged: Mapping[str, Path], epoch: int) -> dict:
    """Before the partition is attached: it holds exactly the staged files, each whole and in a place of its own.

    Ferox's own reader opens it. mcopy wrote it, so that a fault of mtools would not hide itself.
    What no file decides, the number of the volume and the times, has to be the fixed time, or the next build differs.
    """
    fat, found, rows, regions = boot_path.fat_of(image), [], {}, []
    names = {name.lower(): name for name in staged}
    for name in sorted(set(names) - set(fat.files)):
        found.append(Diagnostic("unsatisfied-input", f"{ESP}{names[name]}", "is not in the EFI system partition", subject=names[name]))
    for name in sorted(fat.files):
        data, places = fat.content(name), fat.extents(fat.files[name][0])
        rows[names.get(name, name)] = {"bytes": len(data), "digest": sha256(data),
                                       "extents": [{"start": start, "bytes": size} for start, size in places]}
        regions += [{"owner": name, "start": start, "end": start + size} for start, size in places]
        if name not in names:
            found.append(Diagnostic("unplanned-file", f"{ESP}{name}", "is in the partition, and was not staged", subject=name))
        elif sha256(data) != file_digest(staged[names[name]]):
            found.append(Diagnostic("other-payload", f"{ESP}{names[name]}", "is not the staged file", subject=names[name]))
    made, moment = fat.generated(), f"{datetime.fromtimestamp(epoch, timezone.utc):%Y-%m-%d %H:%M:%S}"
    found += [Diagnostic("unfixed-metadata", f"/{ESP}/{name}", f"is {made[name]}, and the time of the build gives {wanted}", subject=name)
              for name, wanted in (("serial", f"{epoch:08x}"), ("times", [moment])) if made[name] != wanted]
    if found:
        raise Refusal(found)
    check_extents(regions, image.stat().st_size)
    return {"files": rows, "clusterBytes": fat.per_cluster * fat.sector, "fat": fat.bits, "generated": made}


# --- The index of the payload ------------------------------------------------------------


def index(layout: Mapping, files: Mapping[str, Path], partition: Mapping[str, Path], identity: str) -> dict:
    """The digest of every file that a start reads, by its place on the medium."""
    names = [
        name for name in files if name == layout["root"]["path"] or any(fnmatchcase(name, pattern) for pattern in layout["boot"])
    ]
    return {"identity": identity, "files": {
        **{name: file_digest(files[name]) for name in names},
        **{f"{ESP}{name}": file_digest(path) for name, path in partition.items()}}}


def check_index(made: Mapping, files: Mapping[str, Path], partition: Mapping[str, Path]) -> None:
    """Just before the medium is written: every file is still the one that the index names."""
    present = {**files, **{f"{ESP}{name}": path for name, path in partition.items()}}
    found = []
    for name, digest in made["files"].items():
        now = file_digest(present[name]) if name in present else None
        if now != digest:
            found.append(Diagnostic("stale-entry", name, f"the index has {digest}, and the staged file is "
                                    f"{now or 'not there'}", subject=name))
    if found:
        raise Refusal(found)


def compare_index(made: Mapping, iso: Path, staged: Mapping[str, Path], image: Path) -> dict[str, str]:
    """After it is written: the same files, read from the medium itself. `image` is the EFI partition that was attached."""
    files, _ = iso_layout.files(iso)
    result, found = {}, []
    # The BIOS loader finds itself through a table that xorriso writes into it, so those bytes are not compared.
    tables = {entry["sector"] * SECTOR for entry in iso_layout.boot_catalog(iso) if entry["platform"] == "bios"}
    for name, digest in made["files"].items():
        if name.startswith(f"{ESP}/"):
            continue
        if name not in files:
            found.append(Diagnostic("missing-payload", name, "is not on the medium", subject=name))
            continue
        result[name] = contents.digest_of(iso, files[name])
        if files[name]["start"] in tables:
            before, after = staged[name].read_bytes(), contents.read_extent(iso, files[name])
            same = len(before) == len(after) and before[:8] + before[64:] == after[:8] + after[64:]
        else:
            same = result[name] == digest
        if not same:
            found.append(Diagnostic("other-payload", name, f"is {result[name]}, and the index has {digest}", subject=name))
    part, digest = next((item for item in iso_layout.inspect(iso)["partitions"] if item["efiSystem"]), None), file_digest(image)
    result[ESP] = contents.digest_of(iso, part) if part else "absent"
    if result[ESP] != digest:
        found.append(Diagnostic("other-payload", f"/{ESP}", f"is {result[ESP]}, not {digest}", subject=ESP))
    inside = [name for name in made["files"] if name.startswith(f"{ESP}/")]
    if inside and part and part["start"] + part["bytes"] <= iso.stat().st_size:
        fat = boot_path.fat_of(iso, part["start"])  # so that a difference has the name of a file
        for name in inside:
            data = fat.content(name.removeprefix(ESP))
            result[name] = "absent" if data is None else sha256(data)
            if result[name] != made["files"][name]:
                found.append(Diagnostic("other-payload", name, f"is {result[name]}, and the index has {made['files'][name]}",
                                        subject=name))
    if found:
        raise Refusal(found)
    return result
