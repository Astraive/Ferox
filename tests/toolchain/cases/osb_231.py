"""OSB-231: from the BIOS catalog of a finished ISO to every file that the entry needs."""
import evidence
from boot_medium import BOOT, INPUTS, LIMIT, efi, follow, one, write
from ferox_image.documents import sha256

ticket = evidence.Ticket("OSB-231", "BIOS loader reachability report", limits=(LIMIT,))


@ticket.reference("Read the BIOS entry from the finished ISO, and compare the files that it leads to with the tree.",
                  expected="The selected loader and referenced assets match the reviewed tree.",
                  require={"kernel": True, "initramfs": True, "menu": True, "loader": "/boot/syslinux/isolinux.bin"}, inputs=INPUTS)
def reachable_files(work):
    route = follow(work, write(work))["routes"]["x86_64-bios"]
    entry, = route["entries"]
    return {"loader": route["loader"]["asset"], "kernel": entry["kernel"]["digest"] == sha256(efi(0x8664, b"kernel stand-in")),
            "initramfs": [item["digest"] for item in entry["initramfs"]] == [sha256(b"initramfs stand-in\n" * 500)],
            "menu": entry["modules"] == {"/boot/syslinux/menu.c32": sha256(b"menu stand-in")}, "route": route}


@ticket.contrasting("Remove the kernel from the finished tree.",
                    expected="Report the broken reference and keep handoff unverified.",
                    require={"report": None, "refused": one("broken-reference", f"/{BOOT}/vmlinuz-linux", "x86_64-bios")},
                    inputs=INPUTS)
def absent_kernel(work):
    iso, reports = write(work, lambda disc: (disc / BOOT / "vmlinuz-linux").unlink()), []
    return {"refused": evidence.refusals(lambda: reports.append(follow(work, iso))), "report": reports[0] if reports else None}


@ticket.contrasting("Remove the module that the loader's menu needs.",
                    expected="Report the broken reference and keep handoff unverified.",
                    require={"report": None, "refused": one("broken-reference", "/boot/syslinux/menu.c32", "x86_64-bios")},
                    inputs=INPUTS)
def absent_menu(work):
    iso, reports = write(work, lambda disc: (disc / "boot/syslinux/menu.c32").unlink()), []
    return {"refused": evidence.refusals(lambda: reports.append(follow(work, iso))), "report": reports[0] if reports else None}
