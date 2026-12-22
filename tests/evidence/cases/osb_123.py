"""OSB-123: the directories that the first program mounts on and writes to."""
from dataclasses import replace
import stat

import evidence
from early_fixture import INPUTS, LIMIT, archive, open_lab
from ferox_image.initramfs import check_directories

ticket = evidence.Ticket("OSB-123", "Early directory inventory", limits=(LIMIT,))


@ticket.reference("Compare the archive with the declared directories.",
                  expected="Directory types and numeric owners match the specification.",
                  require={"kinds": ["directory 0755 0:0"], "mountTargets": True}, inputs=INPUTS)
def declared_directories(work):
    lab = open_lab(work)
    found = check_directories(archive(lab.members()), lab.policy.directories)
    return {"kinds": sorted({f"{row['kind']} {row['mode']} {row['owner']}" for row in found.values()}),
            "mountTargets": {"dev", "proc", "run", "sys", "sysroot"} <= found.keys(), "directories": found}


def refused(work, **changes):
    lab = open_lab(work)
    members = lab.members()
    members["proc"] = replace(members["proc"], **changes)
    return evidence.refusals(lambda: check_directories(archive(members), lab.policy.directories))


@ticket.contrasting("Put a regular file in the place of /proc.", expected="Fail preflight with its path and expected type.",
                    require={"refused": [{"code": "wrong-type", "path": "/proc", "subject": "proc", "related": []}]}, inputs=INPUTS)
def file_for_directory(work):
    return {"refused": refused(work, mode=stat.S_IFREG | 0o644)}


@ticket.contrasting("Give /proc to user 1000.", expected="Fail preflight with its path and owner.",
                    require={"refused": [{"code": "wrong-owner", "path": "/proc", "subject": "proc", "related": []}]}, inputs=INPUTS)
def foreign_owner(work):
    return {"refused": refused(work, uid=1000)}
