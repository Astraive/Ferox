"""OSB-194: every link of the root leads to something in the root."""
import evidence
from ferox_image.root_ledger import check_links
from root_fixture import INPUTS, LIMIT, Lab, found

ticket = evidence.Ticket("OSB-194", "Target link audit", limits=(LIMIT,))


@ticket.reference("Follow every link of the small root, by its inventory alone.", expected="Each required link resolves to the intended guest object.",
                  require={"found": [], "leads": {
                      "bin": "usr/bin", "etc/systemd/system/multi-user.target.wants/console.service": "usr/lib/systemd/system/check-disk.timer",
                      "lib64": "usr/lib", "usr/bin/sh": "usr/bin/bash", "usr/lib64": "usr/lib", "usr/share/licenses/bash": "usr/share/licenses/glibc",
                      "var/run": "run"}}, inputs=INPUTS)
def every_link(work):
    audit, problems = check_links(Lab(work).rows, {})
    return {"found": found(problems), "leads": {path: row["leads"] for path, row in audit.items()}, "audit": audit}


@ticket.contrasting("Let links lead to /etc/hosts, which every builder has and the root does not, out of the root, and in a circle.",
                    expected="Flag the unresolved guest path even if the builder has that file.",
                    require={"found": [{"code": "unresolved-link", "at": "/etc/circle", "related": ["/etc/circle"]},
                                       {"code": "unresolved-link", "at": "/etc/names", "related": ["/etc/hosts"]},
                                       {"code": "unresolved-link", "at": "/etc/outside", "related": ["/etc/hosts"]}],
                             "atStart": "proc/self/mounts"}, inputs=INPUTS)
def absent_target(work):
    def edit(data):
        data["packages"]["filesystem"]["files"] |= {
            "etc/names": {"link": "/etc/hosts"}, "etc/outside": {"link": "../../../../etc/hosts"}, "etc/circle": {"link": "circle"},
            "etc/mtab": {"link": "../proc/self/mounts"}}
    audit, problems = check_links(Lab(work, edit).rows, {})
    return {"found": found(problems), "atStart": audit["etc/mtab"]["leads"]}
