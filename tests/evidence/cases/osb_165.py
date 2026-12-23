"""OSB-165: the live session's access model rejects a login that needs anything remote."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_logins

ticket = evidence.Ticket(
    "OSB-165", "Access decision record",
    limits=("A made-up unit tree. The decision and its walk-through are in docs/architecture/live-session.md, "
            "and the observed boot, administration and logout are in tests/boot/observed.",))


@ticket.reference("Follow the default target to the local login.",
                  expected="Every transition is local.",
                  require={"needed": ["getty@tty1.service", "sysinit.target"], "problems": []}, inputs=live.INPUTS)
def local_login(work):
    with live.session(work) as (policy, units):
        return {"needed": sorted(units.needed(policy.logins[0])), "problems": live.found(check_logins(policy, units))}


@ticket.contrasting("Let the login require an account service that is not there and is reached over the network.",
                    expected="Reject the flow, since it cannot establish local access offline.",
                    require={"problems": [
                        {"code": "missing-requirement", "at": "/getty@tty1.service", "subject": "remote-accounts.service",
                         "related": ["getty@tty1.service"]}]}, inputs=live.INPUTS)
def account_service_unavailable(work):
    def require(files, _links):
        files["etc/systemd/system/getty@.service.d/accounts.conf"] = "[Unit]\nRequires=remote-accounts.service\n"
    with live.session(work, require) as (policy, units):
        return {"problems": live.found(check_logins(policy, units))}
