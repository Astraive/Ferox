"""BLD-013: both firmware routes start the same kernel, initramfs and root."""
import evidence
from boot_medium import BOOT, IDENTITY, IMAGE, INPUTS, LIMIT, efi, follow, one, refused, write

PAYLOAD, RECORD = "/ferox/x86_64/airootfs.sfs", "/ferox/x86_64/airootfs.sha512"
ticket = evidence.Ticket("BLD-013", "Shared payload of both boot routes", limits=(LIMIT,))


@ticket.reference("Follow both loaders of one medium. The UEFI one reads copies in its own partition.",
                  expected="The kernel, the initramfs and the single root are the same.",
                  require={"routes": ["x86_64-bios", "x86_64-uefi"], "kernels": 1, "initramfs": 1,
                           "root": "/ferox/x86_64/airootfs.sfs", "medium": IDENTITY, "image": IMAGE}, inputs=INPUTS)
def same_payload(work):
    report = follow(work, write(work))
    entries = [entry for route in report["routes"].values() for entry in route["entries"]]
    return {"routes": sorted(report["routes"]), "kernels": len({entry["kernel"]["digest"] for entry in entries}),
            "initramfs": len({item["digest"] for entry in entries for item in entry["initramfs"]}),
            "root": report["shared"]["root"], "medium": report["shared"]["medium"],
            "image": report["shared"]["image"], "shared": report["shared"]}


@ticket.contrasting("Put another kernel into the EFI system partition.",
                    expected="The mismatch is an explicit failure before the image gets its name.",
                    require={"refused": one("diverging-routes", "/entries", "payload", "x86_64-bios (ferox)",
                                            "x86_64-uefi (01-ferox.conf)")}, inputs=INPUTS)
def other_kernel(work):
    return refused(work, lambda disc: None, lambda esp: (esp / BOOT / "vmlinuz-linux").write_bytes(efi(0x8664, b"another kernel")))


@ticket.contrasting("Pack another root without a new digest beside it, and then leave the digest out.",
                    expected="The start would stop at this root, so the build stops first.",
                    require={"other": one("wrong-record", RECORD, PAYLOAD), "absent": one("missing-record", RECORD, PAYLOAD)},
                    inputs=INPUTS)
def digest_of_another_root(work):
    other = refused(work, lambda disc: (disc / PAYLOAD[1:]).write_bytes(b"hsqs another root"))
    absent = refused(work, lambda disc: (disc / RECORD[1:]).unlink())
    return {"other": other["refused"], "absent": absent["refused"]}


@ticket.contrasting("Put the root of another image on the medium, with its own record, and then a record that names no image.",
                    expected="The boot entries ask for another root, so the build stops.",
                    require={"other": one("other-image", RECORD, PAYLOAD, "b" * 64), "nameless": one("other-image", RECORD, PAYLOAD)},
                    inputs=INPUTS)
def root_of_another_image(work):
    def record(change):
        return refused(work, lambda disc: (disc / RECORD[1:]).write_text(change((disc / RECORD[1:]).read_text())))["refused"]
    return {"other": record(lambda text: text.replace(IMAGE, "b" * 64)), "nameless": record(lambda text: text.partition("#")[0])}
