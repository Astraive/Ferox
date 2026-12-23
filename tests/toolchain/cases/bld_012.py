"""BLD-012: the UEFI loader's entry leads to the same files, in the EFI system partition."""
import evidence
from boot_medium import BOOT, INPUTS, LIMIT, appended, efi, follow, one, refused, write

ticket = evidence.Ticket(
    "BLD-012", "UEFI loader entry against its target",
    limits=(LIMIT, "Secure Boot is not claimed: the target policy excludes it. Nothing here says anything about the BIOS route."))


@ticket.reference("Follow the UEFI boot loader into the EFI system partition.",
                  expected="The path is recognized when the assets agree.",
                  require={"loader": "/efi/boot/bootx64.efi", "machine": "x86_64", "partition": 2,
                           "kernel": f"/{BOOT}/vmlinuz-linux", "root": "/ferox/x86_64/airootfs.sfs"}, inputs=INPUTS)
def valid_entry(work):
    route = follow(work, write(work))["routes"]["x86_64-uefi"]
    entry, = route["entries"]
    return {"loader": route["loader"]["asset"], "machine": route["loader"]["machine"], "partition": route["loader"]["partition"],
            "kernel": entry["kernel"]["path"], "root": entry["root"], "route": route}


@ticket.contrasting("Put a loader for 64-bit Arm in the place of the x86 one.", expected="The wrong loader is rejected.",
                    require={"refused": one("mismatched-loader", "/efi/boot/bootx64.efi", "x86_64-uefi", "uefi", "aarch64")},
                    inputs=INPUTS)
def loader_for_another_processor(work):
    return refused(work, lambda disc: None, lambda esp: (esp / "EFI/BOOT/BOOTx64.EFI").write_bytes(efi(0xAA64)))


@ticket.contrasting("Mark the boot entry as one for 64-bit Arm.", expected="The wrong entry is rejected.",
                    require={"refused": one("mismatched-entry", "/loader/entries/01-ferox.conf", "x86_64-uefi")}, inputs=INPUTS)
def entry_for_another_processor(work):
    return refused(work, lambda disc: None, appended("loader/entries/01-ferox.conf", "architecture aa64"))
