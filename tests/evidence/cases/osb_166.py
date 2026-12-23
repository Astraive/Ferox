"""OSB-166: the live user and the services have separate identities."""
import evidence
from ferox_image.documents import parse_json
from ferox_image.live_session import check_account_source, decode

ticket = evidence.Ticket(
    "OSB-166", "Identity allocation fixture",
    limits=("Compares the reviewed policy with the profile, before a root exists. The build compares a finished root "
            "with the same policy.",))
POLICY = "image/live-session.json"
SOURCE = "image/profile/airootfs/usr/lib/sysusers.d/ferox-live.conf"


@ticket.reference("List the identities of the reviewed policy, and compare the file that makes the live user.",
                  expected="Interactive and service identities have distinct roles and ownership.",
                  require={"interactive": [["live", 1000, "/home/live"]], "administration": [["root", 0, "/root"]],
                           "servicesThatCanLogIn": [], "sourceProblems": []}, inputs=(POLICY, SOURCE))
def reviewed_identities(work):
    policy = decode((work / "live-session.json").read_bytes())
    roles = {role: [[one.name, one.uid, one.home] for one in policy.identities if one.role == role]
             for role in ("interactive", "administration", "service")}
    return {**roles, "servicesThatCanLogIn": [one.name for one in policy.identities
                                              if one.role == "service" and one.can_log_in],
            "sourceProblems": [str(problem) for problem in
                               check_account_source(policy, (work / "ferox-live.conf").read_text(encoding="utf-8"))]}


@ticket.contrasting("Give the live user the number of systemd-network.",
                    expected="Report a collision before root assembly.",
                    require={"refused": [
                        {"code": "identity-collision", "path": "/identities", "subject": "systemd-network",
                         "related": ["live"]},
                        {"code": "role-mismatch", "path": "/identities", "subject": "live", "related": []}]},
                    inputs=(POLICY,))
def service_number_for_the_live_user(work):
    number = next(one["uid"] for one in parse_json((work / "live-session.json").read_bytes())["identities"]
                  if one["name"] == "systemd-network")

    def collide(policy):
        next(one for one in policy["identities"] if one["name"] == "live")["uid"] = number
    data = evidence.changed(work / "live-session.json", "collision.json", collide)
    return {"refused": evidence.refusals(lambda: decode(data))}
