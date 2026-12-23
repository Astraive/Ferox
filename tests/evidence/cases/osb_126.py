"""OSB-126: the kernel can start the first program."""
from dataclasses import replace

import evidence
from early_fixture import INPUTS, LIMIT, archive, open_lab, programs
from ferox_image.initramfs import check_commands, check_entry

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


@ticket.contrasting("Keep /init executable, but not the shell that it names.",
                    expected="Report an unusable entry point before guest launch.",
                    require={"init": {"code": "unusable-interpreter", "path": "/init", "subject": "init",
                                      "related": ["usr/bin/busybox"]}}, inputs=INPUTS)
def shell_not_executable(work):
    lab = open_lab(work)
    members = lab.members()
    members["usr/bin/busybox"] = replace(members["usr/bin/busybox"], mode=0o100644)
    refused = evidence.refusals(lambda: programs(members))
    return {"init": next((item for item in refused if item["subject"] == "init"), None), "refused": refused}


@ticket.contrasting("Remove the executable bit of a hook. /init passes over such a hook without a word.",
                    expected="Report the hook.",
                    require={"refused": [{"code": "missing-command", "path": "/hooks~1ferox-live", "subject": "hooks/ferox-live",
                                          "related": []}]}, inputs=INPUTS)
def hook_not_executable(work):
    lab = open_lab(work)
    members = lab.members()
    members["hooks/ferox-live"] = replace(members["hooks/ferox-live"], mode=0o100644)
    return {"refused": evidence.refusals(lambda: check_commands(archive(members), programs(members), lab.policy.commands))}


@ticket.contrasting("Remove the name under which /init calls the module loader.",
                    expected="Report the command that the first program cannot find.",
                    require={"refused": [{"code": "missing-command", "path": path, "subject": name, "related": []}
                                         for path, name in (("/sbin~1modprobe", "sbin/modprobe"),
                                                            ("/usr~1bin~1modprobe", "usr/bin/modprobe"))]}, inputs=INPUTS)
def absent_command(work):
    lab = open_lab(work)
    members = lab.members()
    del members["usr/bin/modprobe"]
    return {"refused": evidence.refusals(lambda: check_commands(archive(members), programs(members), lab.policy.commands))}
