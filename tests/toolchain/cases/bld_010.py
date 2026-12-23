"""BLD-010: a medium has one root and every planned entry, and its boot entries look for this medium."""
import evidence
from small_medium import FIXTURE, MARK, codes, describe

ticket = evidence.Ticket(
    "BLD-010", "Media layout inspection",
    limits=("A small medium with fillers in place of boot loaders. Every build inspects the real one with "
            "image/media-layout.json.",))


@ticket.reference("Inspect a small medium with one root, two boot loaders and its records.",
                  expected="The valid layout reconciles with the planned artifact.",
                  require={"identity": MARK, "roles": {"boot": 5, "record": 2, "root": 1}, "catalog": ["bios", "uefi"]},
                  inputs=(FIXTURE,))
def planned_layout(work):
    media = describe(work)["media"]
    roles = [row["role"] for row in media["files"].values()]
    return {"identity": media["identity"], "roles": {role: roles.count(role) for role in sorted(set(roles))},
            "catalog": [entry["platform"] for entry in media["catalog"]], "files": sorted(media["files"])}


@ticket.contrasting("Add a second packed root; leave out the entry of the UEFI loader; let an entry look for another medium "
                    "or for a device.",
                    expected="Duplicate roots and missing entries are rejected by name.",
                    require={"secondRoot": [["second-root", "/boot/syslinux/spare"]],
                             "missingEntry": [["missing-entry", "/loader/entries/01-small.conf"]],
                             "otherMedium": [["other-medium", "/loader/entries/01-small.conf"]],
                             "deviceName": [["device-name", "/loader/entries/01-small.conf"]]}, inputs=(FIXTURE,))
def altered_layouts(work):
    entry = "loader/entries/01-small.conf"
    changes = {
        "secondRoot": lambda tree: (tree / "boot/syslinux/spare").write_bytes((tree / "small/x86_64/airootfs.sfs").read_bytes()),
        "missingEntry": lambda tree: (tree / entry).unlink(),
        "otherMedium": lambda tree: (tree / entry).write_text("options archisosearchuuid=1999-01-01-00-00-00-00\n"),
        "deviceName": lambda tree: (tree / entry).write_text(f"options archisosearchuuid={MARK} root=/dev/sda1\n")}
    return {name: codes(evidence.refusals(lambda change=change: describe(work, change))) for name, change in changes.items()}
