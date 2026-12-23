"""VER-002: where a boot fixture comes from, and what it may not be used for."""
from collections import Counter

import evidence
from ferox_image import fixtures
from ferox_image.documents import canonical_bytes, sha256

ticket = evidence.Ticket(
    "VER-002", "Boot fixture register", limits=
    ("Three made-up fixtures and receipts. scripts/check-boot-fixtures.py applies the same code to tests/boot/fixtures.json: to the "
     "files of the repository, to the firmware of the computer that runs the boot tests, and to their stand-ins and receipts.",
     "A checksum shows that a file is the registered one. Whether its source may be trusted, or passed on, is what a person wrote "
     "into the register."))
REGISTER = "tests/boot/fixtures.json"
FILES = {"loader.bin": b"a filler for a loader\n", "firmware.bin": b"a filler for firmware\n", "reference.iso": b"a filler for an image\n"}
KINDS = {"loader.bin": ("generated", "repository"), "firmware.bin": ("vm-firmware", "runner"),
         "reference.iso": ("reference-distribution", "beside")}


def register(work, edit=lambda rows: None) -> fixtures.Register:
    """Write the files and their register, and let `edit` change the rows."""
    rows = {}
    for name, content in FILES.items():
        (work / name).write_bytes(content)
        rows[name.partition(".")[0]] = {
            "class": KINDS[name][0], "place": KINDS[name][1], "files": {name: sha256(content)}, "source": "written for this case",
            "scope": "calibrates this check", "disposition": "deleted with the case", "redistribute": False, "consumer": __name__}
    edit(rows)
    data = canonical_bytes({"schemaVersion": 1, "kind": "ferox-boot-fixtures", "fixtures": rows})
    (work / "register.json").write_bytes(data)
    return fixtures.decode(data)


def compared(work, rows) -> list[list]:
    def digest(name):
        return sha256((work / name).read_bytes()) if (work / name).is_file() else None
    return [[item.code, item.subject] for place in fixtures.PLACES for item in fixtures.check(rows, place, digest)]


def receipt(kind: str, name: str, firmware: str = "firmware.bin") -> dict:
    """A test receipt of a virtual machine that started this file."""
    return {"subject": {"kind": kind, "identity": name, "sha256": sha256(FILES[name]).partition(":")[2]}, "target": {
        "id": "small-machine", "modality": "vm", "configuration": f"QEMU, firmware bios [{firmware} sha256 {sha256(FILES[firmware]).partition(':')[2]}]"}}


def claims(rows, *offered) -> list[list]:
    return [[item.code, item.path] for one in offered for item in fixtures.misused(rows, one)]


@ticket.reference(
    "Register a loader, a firmware and an image of another distribution, with receipts that call the last two what they are. Read "
    "the real register too.",
    expected="Every file is the registered one, and keeps its class.", require={
        "files": [], "claims": [], "classes": {"firmware": "vm-firmware", "loader": "generated", "reference": "reference-distribution"},
        "registered": {"generated": 2, "reference-distribution": 1, "vm-firmware": 3}
    }, inputs=(REGISTER,))
def registered(work):
    rows, real = register(work), fixtures.decode((work / "fixtures.json").read_bytes())
    return {"files": compared(work, rows), "claims": claims(rows, receipt("fixture", "reference.iso")),
            "classes": {name: row["class"] for name, row in sorted(rows.items())},
            "registered": dict(sorted(Counter(row["class"] for row in real.values()).items()))}


@ticket.contrasting(
    "Change one byte of the loader. In another run, offer the image of the other distribution as an image of Ferox.",
    expected="Both substitutions are reported, each for itself, and the untouched fixtures keep their class.", require={
        "altered": [["altered-fixture", "loader"]], "alteredClaims": [], "relabelled": [["fixture-as-ferox", "/subject"]],
        "relabelledFiles": [], "firmware": "vm-firmware"
    }, inputs=(REGISTER,))
def substitutions(work):
    rows = register(work)
    relabelled = claims(rows, receipt("image", "reference.iso"))
    files = compared(work, rows)
    (work / "loader.bin").write_bytes(FILES["loader.bin"].replace(b"a", b"b", 1))
    return {"altered": compared(work, rows), "alteredClaims": claims(rows, receipt("fixture", "reference.iso")),
            "relabelled": relabelled, "relabelledFiles": files, "firmware": rows["firmware"]["class"]}


@ticket.contrasting(
    "Leave out what the check needs: the checksum of a row, its class, the file itself, the firmware's row, and the firmware in a "
    "virtual machine's receipt, once with a verdict and once of a machine that was never started.",
    expected="Each gap is reported and closes nothing.", require={
        "checksum": ["missing-checksum"], "class": ["unknown-provenance"], "ferox": ["unknown-provenance"],
        "file": [["missing-fixture", "loader"]], "firmware": [["unknown-provenance", "/target/configuration"]],
        "unnamed": [["unknown-provenance", "/target/configuration"]], "notStarted": []
    }, inputs=(REGISTER,))
def withheld(work):
    def refused(edit):
        return [item["code"] for item in evidence.refusals(lambda: register(work, edit))]
    seen = {"checksum": refused(lambda rows: rows["loader"].update(files={"loader.bin": ""})),
            "class": refused(lambda rows: rows["loader"].update({"class": "from my computer"})),
            "ferox": refused(lambda rows: rows["reference"].update({"class": "ferox-image"}))}
    unnamed = receipt("fixture", "reference.iso")
    unnamed["target"]["configuration"] = "QEMU, firmware bios"
    seen |= {name: claims(register(work), unnamed | {"observation": {"verdict": verdict}})
             for name, verdict in (("unnamed", "Pass"), ("notStarted", "Not run"))}
    rows = register(work, lambda rows: rows.pop("firmware"))
    (work / "loader.bin").unlink()
    return seen | {"file": compared(work, rows), "firmware": claims(rows, receipt("fixture", "reference.iso"))}
