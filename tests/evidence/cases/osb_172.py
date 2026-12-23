"""OSB-172: a missing wish is tolerated, a missing requirement holds the target."""
import evidence
import live_fixture as live
from ferox_image.live_session import absent_options, check_logins

ticket = evidence.Ticket("OSB-172", "Typed service dependency report",
                         limits=("A made-up unit tree. The kinds are systemd's own: Wants= against Requires=.",))


@ticket.reference("Remove an optional service, and leave the link that wishes for it.",
                  expected="Preserve the mandatory path to the terminal.",
                  require={"edge": "wants", "absentOptions": ["network-manager.service"], "problems": []},
                  inputs=live.INPUTS)
def optional_absent(work):
    with live.session(work, lambda files, _: files.pop(f"{live.SYSTEM}/network-manager.service")) as (policy, units):
        return {"edge": units.started("default.target")["network-manager.service"].kind,
                "absentOptions": absent_options(units), "problems": live.found(check_logins(policy, units))}


@ticket.contrasting("Remove a target that the login requires.",
                    expected="Identify affected services and hold the target.",
                    require={"problems": [
                        {"code": "missing-requirement", "at": "/getty@tty1.service", "subject": "sysinit.target",
                         "related": ["basic.target", "cleanup.timer", "getty@tty1.service", "log.socket",
                                     "multi-user.target", "network-manager.service", "user-sessions.service"]}]},
                    inputs=live.INPUTS)
def requirement_absent(work):
    with live.session(work, lambda files, _: files.pop(f"{live.SYSTEM}/sysinit.target")) as (policy, units):
        return {"problems": live.found(check_logins(policy, units))}
