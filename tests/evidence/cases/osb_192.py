"""OSB-192: a directory of several packages keeps all of them in its record, and one owner and mode."""
import evidence
from ferox_image.native_root import shared_directories
from root_fixture import INPUTS, LIMIT, Lab

ticket = evidence.Ticket("OSB-192", "Shared directory comparison", limits=(LIMIT,))
PLACE = "usr/share/licenses"


@ticket.reference("Compare the directories that five packages declare.",
                  expected="Retain both contributors and agreed directory metadata.",
                  require={"licenses": {"packages": ["bash", "glibc"], "mode": "0755", "owner": 0, "group": 0}}, inputs=INPUTS)
def agreed(work):
    rows = shared_directories(Lab(work).contributed, {})
    return {"licenses": rows[PLACE], "directories": rows}


def private(data):
    data["packages"]["bash"]["files"][f"{PLACE}/"] = {"mode": "0700", "group": 5}


@ticket.contrasting("Let one of the two want another mode and group.", expected="Report the conflicting records before reconciliation.",
                    require={"refused": [{"code": "directory-conflict", "path": f"/{PLACE}", "subject": PLACE,
                                          "related": ["bash: 0700 0:5", "glibc: 0755 0:0"]}]}, inputs=INPUTS)
def contradiction(work):
    contributed = Lab(work, private).contributed
    return {"refused": evidence.refusals(lambda: shared_directories(contributed, {}))}


@ticket.contrasting("Decide the same contradiction in image/root-files.json, and one that is none.",
                    expected="The decision is used with both contributors kept, and the unneeded one is refused.",
                    require={"decided": {"packages": ["bash", "glibc"], "mode": "0755", "owner": 0, "group": 0},
                             "unneeded": [{"code": "unneeded-decision", "path": f"/{PLACE}", "subject": PLACE, "related": []}]}, inputs=INPUTS)
def decision(work):
    agreed = {PLACE: {"mode": "0755", "owner": 0, "group": 0, "why": "Everybody may read licenses."}}
    plain = Lab(work).contributed
    return {"unneeded": evidence.refusals(lambda: shared_directories(plain, agreed)),
            "decided": shared_directories(Lab(work, private).contributed, agreed)[PLACE]}
