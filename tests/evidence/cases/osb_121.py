"""OSB-121: every entry of the initramfs has an origin and a first user."""
from dataclasses import replace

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


@ticket.contrasting("Leave out the hook that finds the medium.", expected="Identify the file that the start needs and lacks.",
                    require={"refused": [{"code": "missing-member", "path": "/hooks~1ferox-live", "subject": "hooks/ferox-live",
                                          "related": []}]}, inputs=INPUTS)
def absent_hook(work):
    lab = open_lab(work)
    members = lab.members()
    del members["hooks/ferox-live"]
    return {"refused": evidence.refusals(lambda: lab.bill(members))}


@ticket.contrasting("Let another user own a script, everybody change a second one, and a program run as its owner.",
                    expected="Identify each entry.",
                    require={"refused": [{"code": "unsafe-member", "path": path, "subject": name, "related": []} for path, name in (
                        ("/hooks~1udev", "hooks/udev"), ("/init", "init"), ("/usr~1bin~1busybox", "usr/bin/busybox"))]},
                    inputs=INPUTS)
def unsafe_modes(work):
    lab = open_lab(work)
    members = lab.members()
    for name, change in (("hooks/udev", {"uid": 1000}), ("init", {"mode": 0o100777}), ("usr/bin/busybox", {"mode": 0o104755})):
        members[name] = replace(members[name], **change)
    return {"refused": evidence.refusals(lambda: lab.bill(members))}
