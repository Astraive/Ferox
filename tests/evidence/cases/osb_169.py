"""OSB-169: no account, member, password or personal file is left in the root that nobody declared."""
import evidence
from ferox_image.account_residue import check
from root_fixture import INPUTS, LIMIT, Lab, found

DECLARED = "u root 0 \"Super User\" /root /usr/bin/bash\ng wheel 998\nu live 1000 \"Live user\" /home/live /bin/bash\nm live wheel\n"
FILES = {
    "usr/lib/sysusers.d/small.conf": DECLARED,
    "etc/passwd": "root:x:0:0:Super User:/root:/usr/bin/bash\nlive:x:1000:1000:Live user:/home/live:/bin/bash\n",
    "etc/shadow": "root:!*:20800::::::\nlive:!*:20800::::::\n", "etc/passwd-": "root:x:0:0:Super User:/root:/usr/bin/bash\n",
    "etc/group": "root:x:0:\nwheel:x:998:live\nlive:x:1000:\n", "etc/gshadow": "root:!*::\nwheel:!*::live\nlive:!*::\n"}
MARK = "SYNTHETIC-PROVISIONING-MARKER"
ticket = evidence.Ticket("OSB-169", "Account residue report",
                         limits=(LIMIT, "The marker is a fixed word that means nothing. A secret inside a file of a package is not looked for."))


def report(work, **changes) -> dict:
    lab = Lab(work, lambda data: data["generated"].update({name: {"text": text} for name, text in {**FILES, **changes}.items()}))
    counts, problems = lab.on_disk(check)
    return {"found": found(problems), "lines": [item.subject for item in problems], "records": counts,
            "printsTheMarker": any(MARK in str(item) for item in problems)}


@ticket.reference("Compare the account files of a neutral root with what its packages declare.", expected="Only permitted bootstrap records remain.",
                  require={"found": [], "records": {"passwd": 2, "passwd-": 1, "shadow": 2, "group": 3, "gshadow": 3}}, inputs=INPUTS)
def neutral_root(work):
    return report(work)


@ticket.contrasting("Put a fixed marker into the places where a setup leaves something: a password behind a lock, a description, a member, an "
                    "account of its own, and a key in the home of root.", expected="Reject its inclusion without printing sensitive values.",
                    require={"printsTheMarker": False, "found": [
                        {"code": "unapproved-record", "at": "/etc/passwd", "related": ["name"]},
                        {"code": "changed-record", "at": "/etc/passwd-", "related": ["description"]},
                        {"code": "password-leftover", "at": "/etc/shadow", "related": ["password"]},
                        {"code": "unapproved-member", "at": "/etc/group", "related": ["members"]},
                        {"code": "personal-data", "at": "/root/.ssh", "related": []}]}, inputs=INPUTS)
def marker(work):
    return report(work, **{
        "etc/passwd": FILES["etc/passwd"] + f"{MARK}:x:1001:1001::/home/x:/bin/bash\n",
        "etc/passwd-": FILES["etc/passwd-"].replace("Super User", MARK),
        "etc/shadow": FILES["etc/shadow"].replace("live:!*", f"live:!{MARK}"),
        "etc/group": FILES["etc/group"].replace("998:live", f"998:live,{MARK}"), "root/.ssh/authorized_keys": MARK})


@ticket.contrasting("Give the live user a password that works.", expected="Reject it without printing it.",
                    require={"printsTheMarker": False, "found": [{"code": "usable-password", "at": "/etc/shadow", "related": ["password"]}],
                             "lines": ["line 2"]}, inputs=INPUTS)
def usable_password(work):
    return report(work, **{"etc/shadow": FILES["etc/shadow"].replace("live:!*", f"live:{MARK}")})
