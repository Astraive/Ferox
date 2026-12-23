"""Where the reusable parts of the boot tests come from, and what they may be used for: tests/boot/fixtures.json.

A fixture is never Ferox. It may exercise or calibrate the tests, and a receipt about it says nothing about an image.
"""
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
import re

from .documents import Diagnostic, Refusal, parse_json
from .lock import Fields

# "generated": made by this repository. "vm-firmware": what a virtual machine starts with. "reference-distribution": made by
# or from another distribution. An image of Ferox, and an image or log of a person, is none of them.
CLASSES = ("generated", "vm-firmware", "reference-distribution")
# In the checkout, installed on the computer that runs the tests, or made for one run, beside a register of its own.
PLACES = ("repository", "runner", "beside")
FIELDS = "class place files source scope disposition redistribute consumer"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
FIRMWARE = re.compile(r"([\w.-]+\.(?:fd|bin)) sha256 ([0-9a-f]{64})")  # as the receipts of the virtual machine tests write it
Register = Mapping[str, Mapping]


def decode(data: bytes) -> Register:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion kind fixtures")
    if (top.value.get("schemaVersion"), top.value.get("kind")) != (1, "ferox-boot-fixtures"):
        top.wrong("unknown-version", "kind", "is no register of boot fixtures of version 1")
    rows = top.value.get("fixtures") if isinstance(top.value.get("fixtures"), dict) else {}
    for name, value in rows.items():
        row = Fields(found, value, ("fixtures", name), FIELDS)
        if row.value.get("class") not in CLASSES:
            row.wrong("unknown-provenance", "class", f"must be one of {', '.join(CLASSES)}; Ferox's own images are no fixtures")
        row.text("place", choices=PLACES)
        for field in ("source", "scope", "disposition", "consumer"):
            row.text(field)
        if not isinstance(row.value.get("redistribute"), bool):
            row.wrong("wrong-type", "redistribute", "must be true or false")
        files = row.value.get("files")
        if not isinstance(files, dict) or not files or not all(DIGEST.fullmatch(str(digest)) for digest in files.values()):
            row.wrong("missing-checksum", "files", "must have a sha256 for at least one file")
    if not rows:
        top.wrong("missing-field", "fixtures", "names no fixture")
    if found:
        raise Refusal(found)
    return rows


def check(register: Register, place: str, digest: Callable[[str], str | None]) -> list[Diagnostic]:
    """Compare the files of one place with the register. `digest` gives what a file has now, or None when it is not there.

    A file can have several rows, one for each version that receipts still name. It has to be one of them.
    """
    known: dict[str, dict[str, str]] = {}
    for name, row in register.items():
        for file, wanted in row["files"].items() if row["place"] == place else ():
            known.setdefault(file, {})[wanted] = name
    return [Diagnostic("missing-fixture" if seen is None else "altered-fixture", f"/{file}", f"has {seen}, the register "
                       f"{' or '.join(rows)}", subject=", ".join(rows.values()))
            for file, rows in known.items() if (seen := digest(file)) not in rows]


def unregistered(register: Register, root: Path, folders: Iterable[str]) -> list[Diagnostic]:
    """Files in the directories of fixtures that no row names."""
    known = {file for row in register.values() for file in row["files"]}
    return [Diagnostic("unknown-provenance", f"/{name}", "nobody registered where this file comes from") for folder in folders
            for path in sorted((root / folder).rglob("*")) if path.is_file() and "__pycache__" not in path.parts
            and (name := path.relative_to(root).as_posix()) not in known]


def misused(register: Register, receipt: Mapping) -> list[Diagnostic]:
    """What a test receipt claims with a fixture that the fixture cannot carry."""
    subject, target = receipt.get("subject") or {}, receipt.get("target") or {}
    known = {digest: (name, row) for name, row in register.items() for digest in row["files"].values()}
    found = []
    if subject.get("kind") == "image" and (owner := known.get(f"sha256:{subject.get('sha256')}")):
        found.append(Diagnostic("fixture-as-ferox", "/subject", f"is the fixture {owner[0]}, of the class {owner[1]['class']}, and "
                                "no image of Ferox", subject=owner[0]))
    firmware = FIRMWARE.findall(target.get("configuration") or "")
    # Without an attempt no machine was there. Everything else that a virtual machine showed, it showed with a firmware.
    if target.get("modality") == "vm" and not firmware and (receipt.get("observation") or {}).get("verdict") != "Not run":
        found.append(Diagnostic("unknown-provenance", "/target/configuration", "names no firmware of the virtual machine with its sha256"))
    for file, digest in firmware:
        if known.get(f"sha256:{digest}", (None, {}))[1].get("class") != "vm-firmware":
            found.append(Diagnostic("unknown-provenance", "/target/configuration", f"{file} is no registered firmware; look at "
                                    "where it comes from and add it to tests/boot/fixtures.json", subject=f"sha256:{digest}"))
    return found
