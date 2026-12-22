"""OSB-122: early programs find their interpreter and libraries in the archive."""
from dataclasses import replace

import evidence
from early_fixture import INPUTS, LIMIT, open_lab, programs

ticket = evidence.Ticket("OSB-122", "Early executable dependency tree", limits=(LIMIT, "The programs were read, not started."))


@ticket.reference("Read every program and script of the archive.",
                  expected="Its interpreter and dependency chain resolve within the archive.",
                  require={"entries": ["hooks/archiso", "hooks/udev", "init", "usr/bin/busybox", "usr/bin/kmod", "usr/bin/mount",
                                       "usr/bin/udevadm"],
                           "init": {"interpreter": ["/usr/bin/ash"], "runtime": {
                               "/lib64/ld-linux-x86-64.so.2": "/usr/lib/ld-linux-x86-64.so.2",
                               "ld-linux-x86-64.so.2": "/usr/lib/ld-linux-x86-64.so.2", "libc.so.6": "/usr/lib/libc.so.6"}}},
                  inputs=INPUTS)
def complete_archive(work):
    tree = programs(open_lab(work).members())
    return {"entries": list(tree), "init": tree["init"], "tree": tree}


@ticket.contrasting("Leave out the interpreter of one hook. The computer that checks has it.",
                    expected="Report the failing entry point without resolving against the builder.",
                    require={"refused": [{"code": "missing-interpreter", "path": "/hooks~1udev", "subject": "hooks/udev",
                                          "related": ["/usr/bin/env"]}]}, inputs=INPUTS)
def missing_interpreter(work):
    members = open_lab(work).members()
    members["hooks/udev"] = replace(members["hooks/udev"], content=b"#!/usr/bin/env sh\n")
    return {"refused": evidence.refusals(lambda: programs(members))}


@ticket.contrasting("Leave out a library that one program needs.",
                    expected="Report the failing entry point without resolving against the builder.",
                    require={"refused": [{"code": "unresolved-library", "path": "/usr~1bin~1kmod", "subject": "usr/bin/kmod",
                                          "related": ["libzstd.so.1", "/usr/bin/kmod"]}]}, inputs=INPUTS)
def missing_library(work):
    members = open_lab(work).members()
    del members["usr/lib/libzstd.so.1.6.0"], members["usr/lib/libzstd.so.1"]
    return {"refused": evidence.refusals(lambda: programs(members))}
