"""OSB-218: one root for everybody, without a preselected profile."""
import evidence
from ferox_image.contents import check_policy
from ferox_image.documents import parse_json
from ferox_image.root_ledger import account
from root_fixture import INPUTS, LIMIT, Lab, found

LAYOUT = "image/media-layout.json"
ticket = evidence.Ticket("OSB-218", "Single-root policy comparison", limits=(LIMIT,))


@ticket.reference("Look for selected profiles in the layout of the medium and in the finished inventory.",
                  expected="Record one zero-profile base with optional tools excluded.",
                  require={"roots": ["/ferox/x86_64/airootfs.sfs"], "profiles": [], "found": []}, inputs=(LAYOUT, *INPUTS))
def one_base(work):
    lab = Lab(work)
    return {**check_policy(parse_json((work / "media-layout.json").read_bytes()), lab.rows), "found": found(lab.account()[1])}


@ticket.contrasting(
    "Add a second root with a preselected profile to the layout.", expected="Reject it as an unapproved edition change.",
    require={
        "refused": [{
            "code": "unapproved-edition", "path": "/roots", "subject": "/ferox/x86_64/gaming.sfs",
            "related": ["/ferox/x86_64/airootfs.sfs"]
        }]
    }, inputs=(LAYOUT, *INPUTS))
def second_root(work):
    changed = parse_json(
        evidence.changed(
            work / "media-layout.json", "two-roots.json", lambda layout: layout["boot"].update({
                "/ferox/x86_64/gaming.sfs": {
                    "use": "The root with the gaming profile.", "owner": "mksquashfs", "consumer": "the initramfs"
                }
            })))
    return {"refused": evidence.refusals(lambda: check_policy(changed, Lab(work).rows))}


@ticket.contrasting(
    "Leave the state of a selected profile in the one root.", expected="Reject that too, by its path.", require={
        "refused": [{
            "code": "unapproved-edition", "path": "/var/lib/ferox/profiles", "subject": "var/lib/ferox/profiles", "related": []
        }, {
            "code": "unapproved-edition", "path": "/var/lib/ferox/profiles/gaming.toml",
            "subject": "var/lib/ferox/profiles/gaming.toml", "related": []
        }], "ledger": ["profile-state", "profile-state"]
    }, inputs=(LAYOUT, *INPUTS))
def selected_profile(work):
    lab = Lab(
        work, lambda data: data["generated"].update(
            {"var/lib/ferox/": {}, "var/lib/ferox/profiles/": {}, "var/lib/ferox/profiles/gaming.toml": {"text": "on\n"}}))
    problems = account(lab.rows, lab.contributed, lab.profile, lab.reviewed)[1]
    return {"refused": evidence.refusals(lambda: check_policy(parse_json((work / "media-layout.json").read_bytes()), lab.rows)),
            "ledger": [item.code for item in problems if item.code == "profile-state"]}
