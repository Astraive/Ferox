"""OSB-121: every entry of the initramfs has an origin and a first user."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image.initramfs import Member

ticket = evidence.Ticket(
    "OSB-121", "Initial archive bill of materials",
    limits=(LIMIT, "The list of the real initramfs is in the log of the image workflow, as CONTENT lines."))


@ticket.reference("Derive the list from the early actions in image/early-boot.json.",
                  expected="Each file has an origin and first consumer.",
                  require={"withoutOrigin": [], "withoutConsumer": [],
                           "sr_mod": ["linux 7.3.8.arch1-1", "stage medium"],
                           "libzstd": ["example-programs 1-1, /usr/lib/libzstd.so.1.6.0", "library of usr/bin/kmod"]},
                  inputs=INPUTS)
def reviewed_contents(work):
    lab = open_lab(work)
    rows = {row["path"]: [row["origin"], row["consumer"]] for row in lab.bill(lab.members())}
    return {"withoutOrigin": [path for path, (origin, _) in rows.items() if not origin],
            "withoutConsumer": [path for path, (_, consumer) in rows.items() if not consumer],
            "sr_mod": rows[f"{lab.base}kernel/drivers/scsi/sr_mod.ko.zst"], "libzstd": rows["usr/lib/libzstd.so.1.6.0"],
            "contents": rows}


@ticket.contrasting("Add a full version control program that no early action uses.",
                    expected="Identify the unowned addition before packing.",
                    require={"refused": [{"code": "unowned-member", "path": "/usr~1bin~1git", "subject": "usr/bin/git",
                                          "related": []}]}, inputs=INPUTS)
def unrelated_program(work):
    lab = open_lab(work)
    members = lab.members()
    lab.files["usr/bin/git"], lab.packages["usr/bin/git"] = members["usr/bin/mount"].content, "git 2-1"
    members["usr/bin/git"] = Member("usr/bin/git", 0o100755, 0, 0, 0, lab.files["usr/bin/git"])
    return {"refused": evidence.refusals(lambda: lab.bill(members))}
