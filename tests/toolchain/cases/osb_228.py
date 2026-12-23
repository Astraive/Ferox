"""OSB-228: the program in the BIOS slot is one for BIOS computers of the target's processor."""
import evidence
from boot_medium import LIMIT, POLICY, efi, isolinux, one, rows
from ferox_image import boot_path

ticket = evidence.Ticket(
    "OSB-228", "BIOS loader identity record",
    limits=(LIMIT, "The build reads the program from the locked package of the loader, before it assembles anything."))


def bios(work):
    return next(row for row in rows(work) if row.firmware == "bios")


@ticket.reference("Inspect the loader's program and its declared target.", expected="The asset maps to the nominated BIOS tuple.",
                  require={"row": "x86_64-bios", "loader": "syslinux", "firmware": "bios", "machine": "x86_64",
                           "asset": "usr/lib/syslinux/bios/isolinux.bin"}, inputs=(POLICY,))
def approved_loader(work):
    return boot_path.check_asset(bios(work), isolinux(), boot_path.ASSETS["syslinux"])


@ticket.contrasting("Provide a program for UEFI in the BIOS slot.",
                    expected="Reject the incompatible pairing before writing a catalog.",
                    require={"refused": one("mismatched-loader", "/usr/lib/syslinux/bios/isolinux.bin", "x86_64-bios", "uefi", "x86_64")},
                    inputs=(POLICY,))
def uefi_program(work):
    return {"refused": evidence.refusals(
        lambda: boot_path.check_asset(bios(work), efi(0x8664), boot_path.ASSETS["syslinux"]))}
