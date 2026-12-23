"""OSB-169: no account, member, password or personal file is left in the root that nobody declared."""
import evidence
from ferox_image import live_session
from ferox_image.account_residue import check
from root_fixture import INPUTS, LIMIT, Lab, found

DECLARED = "u root 0 \"Super User\" /root /usr/bin/bash\ng wheel 998\nu live 1000 \"Live user\" /home/live /bin/bash\nm live wheel\nm root root\n"
FILES = {
    "usr/lib/sysusers.d/small.conf": DECLARED,
    "etc/passwd": "root:x:0:0:Super User:/root:/usr/bin/bash\nlive:x:1000:1000:Live user:/home/live:/bin/bash\n",
    "etc/shadow": "root:!*:20800::::::\nlive:!*:20800::::::\n", "etc/passwd-": "root:x:0:0:Super User:/root:/usr/bin/bash\n",
    "etc/group": "root:x:0:\nwheel:x:998:live\nlive:x:1000:\n", "etc/gshadow": "root:::root\nwheel:!*::live\nlive:!*::\n"}
SESSION = "image/live-session.json"
MARK = "SYNTHETIC-PROVISIONING-MARKER"
ticket = evidence.Ticket(
    "OSB-169", "Account residue report",
    limits=(LIMIT, "The marker is a fixed word that means nothing. A secret inside a file of a package is not looked for."))


def lab_of(work, **changes) -> Lab:
    return Lab(work, lambda data: data["generated"].update({name: {"text": text} for name, text in {**FILES, **changes}.items()}))


def report(work, **changes) -> dict:
    counts, problems = lab_of(work, **changes).on_disk(check)
    return {"found": found(problems), "lines": [item.subject for item in problems], "records": counts,
            "printsTheMarker": any(MARK in str(item) for item in problems)}


@ticket.reference("Compare the account files of a neutral root with what its packages declare. The group root has an empty field in "
                  "gshadow, as in Arch's filesystem package, which admits only members.",
                  expected="Only permitted bootstrap records remain.",
                  require={"found": [], "records": {"passwd": 2, "passwd-": 1, "shadow": 2, "group": 3,
                                                    "gshadow": 3}}, inputs=INPUTS)
def neutral_root(work):
    return report(work)


@ticket.contrasting(
    "Put a fixed marker into the places where a setup leaves something: a password behind a lock, a description, a member, an "
    "account of its own, and a key in the home of root.", expected="Reject its inclusion without printing sensitive values.",
    require={
        "printsTheMarker": False,
        "found": [{"code": "unapproved-record", "at": "/etc/passwd",
                   "related": ["name"]}, {"code": "changed-record", "at": "/etc/passwd-", "related": ["description"]},
                  {"code": "password-leftover", "at": "/etc/shadow",
                   "related": ["password"]}, {"code": "unapproved-member", "at": "/etc/group", "related": ["members"]},
                  {"code": "personal-data", "at": "/root/.ssh", "related": []}]
    }, inputs=INPUTS)
def marker(work):
    return report(work, **{
        "etc/passwd": FILES["etc/passwd"] + f"{MARK}:x:1001:1001::/home/x:/bin/bash\n",
        "etc/passwd-": FILES["etc/passwd-"].replace("Super User", MARK),
        "etc/shadow": FILES["etc/shadow"].replace("live:!*", f"live:!{MARK}"),
        "etc/group": FILES["etc/group"].replace("998:live", f"998:live,{MARK}"), "root/.ssh/authorized_keys": MARK})


@ticket.contrasting(
    "Give the live user a password that works.", expected="Reject it without printing it.", require={
        "printsTheMarker": False, "found": [{"code": "usable-password", "at": "/etc/shadow", "related": ["password"]}],
        "lines": ["line 2"]
    }, inputs=INPUTS)
def usable_password(work):
    return report(work, **{"etc/shadow": FILES["etc/shadow"].replace("live:!*", f"live:{MARK}")})


@ticket.contrasting(
    "Empty the password field of root in passwd and in its backup, where it means that nobody is asked for a password, and that of a "
    "group. The shadow file still has a lock.", expected="Reject each of them, whatever the shadow file says.", require={
        "found": [{"code": "empty-password", "at": f"/etc/{name}", "related": ["password"]}
                  for name in ("passwd", "passwd-", "gshadow")], "lines": ["line 1", "line 1", "line 2"],
        "session": [["usable-password", "root"]]
    }, inputs=(*INPUTS, SESSION))
def empty_password(work):
    changes = {"etc/passwd": FILES["etc/passwd"].replace("root:x:", "root::"),
               "etc/passwd-": FILES["etc/passwd-"].replace("root:x:", "root::"),
               "etc/gshadow": FILES["etc/gshadow"].replace("wheel:!*:", "wheel::")}
    policy = live_session.decode((work / "live-session.json").read_bytes())
    seen = lab_of(work, **changes).on_disk(lambda root: live_session.check_accounts(policy, root))
    return {**report(work, **changes), "session": [[item.code, item.subject] for item in seen if item.code == "usable-password"]}


@ticket.contrasting(
    "Add a second record of the live user, with the number of root.", expected="Reject the second record.",
    require={"found": [{"code": "repeated-record", "at": "/etc/passwd", "related": ["name"]}], "lines": ["line 3"]}, inputs=INPUTS)
def second_record(work):
    return report(work, **{"etc/passwd": FILES["etc/passwd"] + "live:x:0:0:Live user:/root:/bin/bash\n"})
