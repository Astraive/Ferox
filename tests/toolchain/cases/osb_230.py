"""OSB-230: the BIOS boot entry names the shared files and this very medium."""
import evidence
from boot_medium import BOOT, IDENTITY, INPUTS, LIMIT, OTHER, filled, follow, one, refused, write

ticket = evidence.Ticket("OSB-230", "BIOS stanza resolution", limits=(LIMIT,))


@ticket.reference("Resolve the kernel, the initramfs, the medium and the consoles of the profile's entry.",
                  expected="The stanza points to the reviewed shared inputs.",
                  require={"kernel": f"/{BOOT}/vmlinuz-linux", "medium": IDENTITY, "consoles": ["tty0", "ttyS0,115200"],
                           "shared": True}, inputs=INPUTS)
def resolved_entry(work):
    report = follow(work, write(work))
    entry, = report["routes"]["x86_64-bios"]["entries"]
    return {"kernel": entry["kernel"]["path"], "medium": entry["medium"], "consoles": entry["consoles"],
            "shared": [entry["kernel"]["digest"], [item["digest"] for item in entry["initramfs"]], entry["root"]]
            == [report["shared"][name] for name in ("kernel", "initramfs", "root")], "entry": entry}


@ticket.contrasting("Keep the entry of an earlier medium.", expected="Report a stale identity before boot.",
                    require={"refused": one("stale-identity", "/entries/ferox", "x86_64-bios", OTHER)}, inputs=INPUTS)
def earlier_medium(work):
    earlier = filled(work, "syslinux.cfg", OTHER)
    return refused(work, lambda disc: (disc / "boot/syslinux/syslinux.cfg").write_text(earlier))


@ticket.contrasting("Give the entry a second identity after the first one.",
                    expected="Report the conflict, although one of the two is right.",
                    require={"refused": one("repeated-parameter", "/entries/ferox", "x86_64-bios", IDENTITY, IDENTITY)}, inputs=INPUTS)
def two_identities(work):
    twice = filled(work, "syslinux.cfg", IDENTITY).replace("console=tty0", f"archisosearchuuid={IDENTITY} console=tty0")
    return refused(work, lambda disc: (disc / "boot/syslinux/syslinux.cfg").write_text(twice))
