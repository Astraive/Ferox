"""OSB-229: the boot catalog leads a BIOS to the loader, inside the medium."""
import evidence
from boot_medium import INPUTS, LIMIT, follow, one, write
from ferox_image import iso_layout

ticket = evidence.Ticket("OSB-229", "BIOS catalog inspection", limits=(LIMIT,))


@ticket.reference("Read the catalog entry with its loading parameters, and look up the loader in the media tree.",
                  expected="The catalog points to its planned loader extent.",
                  require={"catalogSector": True, "loadSectors": 4, "emulation": False, "asset": "/boot/syslinux/isolinux.bin"},
                  inputs=INPUTS)
def planned_extent(work):
    iso = write(work)
    entry = next(entry for entry in iso_layout.boot_catalog(iso) if entry["platform"] == "bios")
    place = iso_layout.files(iso)[0]["/boot/syslinux/isolinux.bin"]
    loader = follow(work, iso)["routes"]["x86_64-bios"]["loader"]
    return {"catalogSector": entry["sector"] * iso_layout.SECTOR == place["start"], "loadSectors": entry["loadSectors"],
            "emulation": entry["emulation"], "asset": loader["asset"], "entry": entry, "extent": place}


@ticket.contrasting("Set the extent outside the medium.", expected="Reject the reference before lab launch.",
                    require={"refused": one("outside-medium", "/catalog", "x86_64-bios")}, inputs=INPUTS)
def extent_outside(work):
    iso = write(work)
    with iso.open("r+b") as stream:
        catalog = iso_layout.descriptors(lambda number: (stream.seek(number * 2048), stream.read(2048))[1], iso.name)[1]
        stream.seek(catalog * 2048 + 40)
        stream.write((iso.stat().st_size // 2048 + 16).to_bytes(4, "little"))
    return {"refused": evidence.refusals(lambda: follow(work, iso))}
