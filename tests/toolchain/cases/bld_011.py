"""BLD-011: the BIOS loader's entry leads to the kernel, the initramfs and the one root."""
import evidence
from boot_medium import BOOT, INPUTS, LIMIT, follow, one, refused, rows, write
from ferox_image import boot_path

ticket = evidence.Ticket("BLD-011", "BIOS loader entry against the media inventory", limits=(LIMIT,))


@ticket.reference("Follow the BIOS boot loader of a medium whose target matrix includes BIOS.",
                  expected="The static handover is consistent.",
                  require={"loader": "/boot/syslinux/isolinux.bin", "kernel": f"/{BOOT}/vmlinuz-linux",
                           "initramfs": [f"/{BOOT}/initramfs-linux.img"], "root": "/ferox/x86_64/airootfs.sfs",
                           "started": "nothing: only a boot test shows a start"}, inputs=INPUTS)
def consistent_entry(work):
    report = follow(work, write(work))
    route = report["routes"]["x86_64-bios"]
    entry, = route["entries"]
    return {"loader": route["loader"]["asset"], "kernel": entry["kernel"]["path"],
            "initramfs": [item["path"] for item in entry["initramfs"]], "root": entry["root"], "started": report["started"],
            "route": route}


@ticket.contrasting("Leave the initramfs off the medium.", expected="The inconsistent reference is rejected.",
                    require={"refused": one("broken-reference", f"/{BOOT}/initramfs-linux.img", "x86_64-bios")}, inputs=INPUTS)
def absent_initramfs(work):
    return refused(work, lambda disc: (disc / BOOT / "initramfs-linux.img").unlink())


@ticket.contrasting("Keep the BIOS entry on a medium whose target matrix has only UEFI.",
                    expected="An entry that no target asked for is rejected.",
                    require={"refused": one("unplanned-route", "/catalog", None, "bios")}, inputs=INPUTS)
def entry_without_a_target(work):
    iso, uefi = write(work), [row for row in rows(work) if row.firmware == "uefi"]
    try:
        return {"refused": evidence.refusals(lambda: boot_path.follow(boot_path.Medium.open(iso), uefi))}
    finally:
        iso.unlink()
