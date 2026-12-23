"""OSB-198: every number that owns a path is an account of the guest."""
import evidence
from ferox_image.live_session import decode
from ferox_image.root_ledger import accounts, check_owners
from root_fixture import INPUTS, LIMIT, Lab, found

SESSION = "image/live-session.json"
ticket = evidence.Ticket("OSB-198", "File-owner reconciliation",
                         limits=(LIMIT, "The users are the reviewed ones of the live session."))


def tables(work) -> tuple[dict[int, str], dict[int, str]]:
    """The guest's own two files, as text. The computer that checks is not asked for any name."""
    people = decode((work / "live-session.json").read_bytes()).identities
    return (accounts("".join(f"{one.name}:x:{one.uid}:{one.gid}::{one.home}:{one.shell}\n" for one in people)),
            accounts("".join(f"{one.name}:x:{one.gid}:\n" for one in people)))


@ticket.reference(
    "Join the owners of the small root, one directory of the journal's service among them, to the guest's accounts.",
    expected="All required owners resolve without host lookups.",
    require={"found": [], "owners": {"root:root": 39,
                                     "systemd-journal-remote:systemd-journal-remote": 1}}, inputs=(*INPUTS, SESSION))
def known_owners(work):
    lab = Lab(work, lambda data: data["packages"]["filesystem"]["files"].update({"var/log/": {"owner": 975, "group": 975}}))
    counts, problems = check_owners(lab.rows, *tables(work))
    return {"found": found(problems), "owners": counts}


@ticket.contrasting(
    "Give a required directory to number 4242.", expected="Report the unresolved identity and affected path.", require={
        "found": [{"code": "unknown-owner", "at": "/var/log", "related": ["user 4242"]},
                  {"code": "unknown-owner", "at": "/var/log", "related": ["group 4243"]}]
    }, inputs=(*INPUTS, SESSION))
def unknown_owner(work):
    lab = Lab(work, lambda data: data["packages"]["filesystem"]["files"].update({"var/log/": {"owner": 4242, "group": 4243}}))
    return {"found": found(check_owners(lab.rows, *tables(work))[1])}
