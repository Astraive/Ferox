"""OSB-197: every command finds its interpreter and its libraries in the root."""
import evidence
from ferox_image import closure
from root_fixture import INPUTS, LIMIT, Lab, found

ticket = evidence.Ticket(
    "OSB-197", "Executable closure report",
    limits=(LIMIT, "The programs are stand-ins with real headers. They were read with readelf, not started.",
            "Libraries that a program opens by itself while it runs are not seen."))


def closed(lab):
    return lab.on_disk(lambda root: closure.check(root, lab.rows, lab.reviewed["programs"]))


@ticket.reference("Resolve every program and script of the small root.", expected="The target root satisfies the required runtime paths.",
                  require={"found": [], "commands": 3, "resize": {"/lib64/ld-linux-x86-64.so.2": "usr/lib/ld-linux-x86-64.so.2",
                                                                  "libc.so.6": "usr/lib/libc.so.6", "libdisk.so.1": "usr/lib/libdisk.so.1"},
                           "script": {"/bin/sh": "usr/bin/bash", "/lib64/ld-linux-x86-64.so.2": "usr/lib/ld-linux-x86-64.so.2",
                                      "libc.so.6": "usr/lib/libc.so.6"}}, inputs=INPUTS)
def whole_root(work):
    report, problems = closed(Lab(work))
    return {"found": found(problems), "commands": report["commands"], "resize": closure.chain(report, "usr/bin/resize-disk"),
            "script": closure.chain(report, "usr/bin/check-disk"), "needs": report["needs"]}


@ticket.contrasting("Leave out the library of one rarely used disk command.", expected="Report that command and its unresolved dependency.",
                    require={"found": [{"code": "unresolved-need", "at": "/usr/bin/resize-disk", "related": ["libdisk.so.1", "/usr/bin/resize-disk"]}]},
                    inputs=INPUTS)
def missing_library(work):
    return {"found": found(closed(Lab(work, lambda data: data["packages"]["diskio"]["files"].pop("usr/lib/libdisk.so.1")))[1])}


@ticket.contrasting("Let that library need one that is absent, and take the shell of a script away.",
                    expected="Report the commands, and who asks for what is absent.",
                    require={"found": [{"code": "unresolved-need", "at": "/usr/bin/check-disk", "related": ["/bin/sh", "/usr/bin/check-disk"]},
                                       {"code": "unresolved-need", "at": "/usr/bin/resize-disk", "related": ["libuuid.so.1", "/usr/lib/libdisk.so.1"]}]},
                    inputs=INPUTS)
def indirect_need(work):
    def edit(data):
        data["packages"]["diskio"]["files"]["usr/lib/libdisk.so.1"] = {"library": ["libuuid.so.1"]}
        del data["packages"]["bash"]["files"]["usr/bin/sh"]
    return {"found": found(closed(Lab(work, edit))[1])}
