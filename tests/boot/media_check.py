#!/usr/bin/env python3
"""Read an ISO before it is started, and name the first part that is damaged. No guest is needed, and the ISO is only read.

    media_check.py ISO [--build-receipt FILE]

The parts are looked at in the order in which a start needs them. Each one is checked by itself, so a damaged root does not hide
an intact boot catalog, and nothing is said about a kernel or a guest. With a build receipt, the length and the digest have to
be the ones of that build. Exit status 0 when the ISO may be started, 1 when not.
"""
from collections.abc import Callable
from pathlib import Path
import argparse
import hashlib
import json
import re
import struct
import sys

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import boot_path, initramfs, iso_layout, targets  # noqa: E402
from ferox_image.documents import Diagnostic, Refusal  # noqa: E402
from ferox_image.iso_layout import SECTOR  # noqa: E402

PARTS = ("length", "bios-catalog", "efi-image", "initial-archive", "packed-root")
EARLY_ENTRY = "init"  # what the kernel starts first


def refuse(code: str, path: str, message: str, subject: str | None = None) -> Refusal:
    return Refusal([Diagnostic(code, path, message, subject=subject)])


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_length(iso: Path) -> dict:
    """The length that the volume declares, and the end of its last file. A file system can be readable without either."""
    size = iso.stat().st_size
    with iso.open("rb") as stream:
        stream.seek(16 * SECTOR)
        volume = stream.read(SECTOR)
    if volume[1:6] != b"CD001":
        raise refuse("not-an-iso", "/volume", "there is no ISO 9660 volume in this file")
    declared = struct.unpack_from("<I", volume, 80)[0] * SECTOR
    if size < declared:
        raise refuse("truncated-medium", "/volume", f"the volume needs {declared} bytes, and the file has {size}")
    files = iso_layout.files(iso)[0]
    name, last = max(files.items(), key=lambda item: item[1]["start"] + item[1]["bytes"])
    if (end := last["start"] + last["bytes"]) > size:
        raise refuse("truncated-medium", "/files", f"the last file ends at {end}, and the medium at {size}", name)
    return {"bytes": size, "declared": declared, "lastFile": name, "lastByte": end}


def planned() -> dict[str, targets.Row]:
    """The included rows by their firmware."""
    rows = targets.decode((ROOT / "image/targets.json").read_bytes()).rows
    return {row.firmware: row for row in rows if row.decision.status == "included"}


def route(iso: Path, row: targets.Row) -> dict:
    """The boot catalog's entry for a firmware, and the loader that it leads to."""
    medium = boot_path.Medium.open(iso)
    if not medium.catalog:
        raise refuse("missing-catalog", "/catalog", "the medium has no boot catalog", row.id)
    loader, entries, _, _ = boot_path.ROUTES[row.firmware](medium, row)
    if not entries:
        raise refuse("broken-reference", "/entries", "the loader has no entry", row.id)
    return {"loader": loader["asset"], "digest": loader["digest"], "entries": [entry.label for entry in entries]}


def payload(iso: Path) -> tuple[boot_path.Medium, str, str]:
    """The archive and the packed root by their names on the medium. No boot catalog is needed for that."""
    files = iso_layout.files(iso)[0]
    found = [next((name for name in files if re.fullmatch(pattern, name)), None) for pattern in (
        r"/[^/]+/boot/x86_64/initramfs-linux\.img", r"/[^/]+/x86_64/airootfs\.sfs")]
    return boot_path.Medium(iso, files, [], [], ""), *found


def archives(iso: Path) -> dict[str, bytes]:
    """Every copy of the initial archive that a firmware can reach: on the ISO, and in the EFI image if that can be read."""
    medium, name, _ = payload(iso)
    found = {} if name is None else {f"iso:{name}": medium.content(name)}
    try:
        _, entries, content, _ = boot_path.uefi_route(boot_path.Medium.open(iso), planned()["uefi"])
        found |= {f"efi:{path}": data for entry in entries for path in entry.initramfs if (data := content(path)) is not None}
    except (Refusal, ValueError, IndexError, struct.error):
        pass  # that is the finding of the EFI image
    return found


def check_archive(iso: Path) -> dict:
    copies = archives(iso)
    if not copies:
        raise refuse("missing-archive", "/files", "the medium has no initial archive")
    count = {}
    for name, data in copies.items():
        try:
            members = initramfs.read_archive(data).members
        except Refusal as refusal:
            raise refuse(refusal.diagnostics[0].code, name, f"early userspace is incomplete: {refusal.diagnostics[0].message}") from refusal
        if EARLY_ENTRY not in members:
            raise refuse("missing-early-entry", name, "the kernel would find no first program", EARLY_ENTRY)
        count[name] = len(members)
    return {"earlyEntry": EARLY_ENTRY, "copies": count}


def check_root(iso: Path) -> dict:
    """The packed root against the digest that lies beside it, which is what the start compares too."""
    medium, _, name = payload(iso)
    if name is None:
        raise refuse("missing-root", "/files", "the medium has no packed root")
    record = name.removesuffix(".sfs") + ".sha512"
    image = re.search(rb"^# image (.*)$", medium.content(record) or b"", re.MULTILINE)
    return {"path": name, "digest": boot_path.root_record(medium, name, image[1].decode() if image else "")}


def check(iso: Path, built: dict | None = None) -> dict:
    """Every part by itself, and the first damaged one. `built` is the "image" of a build receipt."""
    rows = planned()
    identity = {"file": iso.name, "bytes": iso.stat().st_size, "sha256": digest(iso)}
    checks: dict[str, Callable[[], dict]] = {
        "length": lambda: check_length(iso), "bios-catalog": lambda: route(iso, rows["bios"]), "efi-image": lambda: route(iso, rows["uefi"]),
        "initial-archive": lambda: check_archive(iso), "packed-root": lambda: check_root(iso)}
    parts = {}
    for name, action in checks.items():
        try:
            parts[name] = {"state": "intact", **action()}
        except Refusal as refusal:
            item = refusal.diagnostics[0]
            parts[name] = {"state": "damaged", "code": item.code, "path": item.path, "subject": item.subject, "message": item.message}
        except (ValueError, IndexError, struct.error, UnicodeDecodeError) as error:
            parts[name] = {"state": "damaged", "code": "unreadable", "path": "/", "subject": None, "message": str(error)}
    wanted = built and {"sha256": built["sha256"], "bytes": built.get("sizeBytes")}
    same = None if wanted is None else wanted["sha256"] == identity["sha256"]
    first = next((name for name in PARTS if parts[name]["state"] == "damaged"), None)
    return {"medium": identity, "candidate": wanted, "isCandidate": same, "parts": parts, "stopsAt": first,
            "accepted": first is None and same is not False}


def explain(result: dict) -> str:
    """One sentence for a refused medium."""
    if result["stopsAt"]:
        part = result["parts"][result["stopsAt"]]
        return f"the medium is damaged at its {result['stopsAt']}: {part['code']}: {part['message']}"
    return "the medium is another ISO, and every part of it is whole" if result["isCandidate"] is False else "the medium is whole"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--build-receipt", type=Path, metavar="FILE")
    args = parser.parse_args()
    built = json.loads(args.build_receipt.read_text(encoding="utf-8"))["image"] if args.build_receipt else None
    result = check(args.iso, built)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(explain(result), file=sys.stderr)
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    sys.exit(main())
