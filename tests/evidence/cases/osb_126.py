"""OSB-126: the kernel can start the first program."""
from dataclasses import replace

import evidence
from early_fixture import INPUTS, LIMIT, archive, open_lab, programs
from ferox_image.initramfs import check_entry

ticket = evidence.Ticket("OSB-126", "Initial program preflight", limits=(LIMIT, "The program was not started here."))


@ticket.reference("Inspect /init and the chain below it.",
                  expected="The entry has executable metadata and a complete interpreter chain.",
                  require={"kind": "file", "mode": "0755", "interpreter": ["/usr/bin/ash"], "shell": "busybox"}, inputs=INPUTS)
def reviewed_entry(work):
    lab = open_lab(work)
    members = lab.members()
    entry = check_entry(archive(members), lab.policy.entry, programs(members))
    return {**entry, "shell": members["usr/bin/ash"].target}


@ticket.contrasting("Remove the executable bit.", expected="Report an unusable entry point before guest launch.",
                    require={"refused": [{"code": "unusable-entry", "path": "/init", "subject": "init", "related": []}]}, inputs=INPUTS)
def not_executable(work):
    lab = open_lab(work)
    members = lab.members()
    members["init"] = replace(members["init"], mode=0o100644)
    return {"refused": evidence.refusals(lambda: check_entry(archive(members), lab.policy.entry, programs(members)))}
