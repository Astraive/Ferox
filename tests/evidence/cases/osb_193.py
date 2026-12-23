"""OSB-193: two packages with one file are refused, unless that file is approved and the same in both."""
import evidence
from ferox_image.documents import sha256
from ferox_image.native_root import shared_files
from root_fixture import INPUTS, LIMIT, Lab

ticket = evidence.Ticket("OSB-193", "Path collision record",
                         limits=(LIMIT, "The real packages have no file in common, so no approval is in use."))
PLACE = "usr/share/licenses/common.txt"
APPROVED = {PLACE: "Both bring the same text."}


def both(first: str, second: str):
    def edit(data):
        for name, text in (("bash", first), ("glibc", second)):
            data["packages"][name]["files"][PLACE] = {"text": text}
    return edit


@ticket.reference(
    "Let two packages bring the same approved file.", expected="Record all approved contributors and the content identity.",
    require={"record": {PLACE: {"packages": ["bash", "glibc"], "content": sha256(b"common\n"),
                                "reason": APPROVED[PLACE]}}}, inputs=INPUTS)
def approved_file(work):
    return {"record": shared_files(Lab(work, both("common\n", "common\n")).contributed, APPROVED)}


@ticket.contrasting("Let two packages bring two versions of a file that nobody approved.",
                    expected="Refuse implicit last-writer selection.",
                    require={"codes": ["unapproved-collision"], "contributors": 2}, inputs=INPUTS)
def two_versions(work):
    contributed = Lab(work, both("one\n", "two\n")).contributed
    refused = evidence.refusals(lambda: shared_files(contributed, {}))
    return {"codes": [item["code"] for item in refused], "contributors": len(refused[0]["related"]), "refused": refused}


@ticket.contrasting("Approve the file, and then let one of them change it.", expected="The approval does not choose a winner.",
                    require={"codes": ["different-content"]}, inputs=INPUTS)
def approved_but_different(work):
    contributed = Lab(work, both("one\n", "two\n")).contributed
    refused = evidence.refusals(lambda: shared_files(contributed, APPROVED))
    return {"codes": [item["code"] for item in refused], "refused": refused}


@ticket.contrasting("Approve the file, and then let one of them bring it with another mode.",
                    expected="The approval does not choose a mode either.",
                    require={"codes": ["different-metadata"],
                             "related": ["bash: 0644 0:0", "glibc: 0666 0:0"]}, inputs=INPUTS)
def approved_but_open(work):
    def edit(data):
        both("common\n", "common\n")(data)
        data["packages"]["glibc"]["files"][PLACE]["mode"] = "0666"
    refused = evidence.refusals(lambda: shared_files(Lab(work, edit).contributed, APPROVED))
    return {"codes": [item["code"] for item in refused], "related": [text for item in refused for text in item["related"]]}


@ticket.contrasting("Take the review of /etc/issue away, a packaged file whose place the profile takes.",
                    expected="The profile does not win silently either.",
                    require={"found": [{"code": "implicit-replacement", "at": "/etc/issue",
                                        "related": ["filesystem"]}]}, inputs=INPUTS)
def unreviewed_profile_file(work):
    from root_fixture import found
    return {"found": found(Lab(work, lambda data: data["reviewed"]["replaced"].clear()).account()[1])}
