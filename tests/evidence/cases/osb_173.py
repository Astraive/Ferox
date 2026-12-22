"""OSB-173: the start has a finite order, and a loop is named."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_logins

ticket = evidence.Ticket("OSB-173", "Startup ordering fixture",
                         limits=("A made-up unit tree. The order is one that respects every After= and Before=; systemd "
                                 "starts units that do not wait for each other at the same time.",))


@ticket.reference("Order the units of the default target, several of which wait for the same ones.",
                  expected="Return a finite order preserving dependencies.",
                  require={"units": 12, "violations": []}, inputs=live.INPUTS)
def converging_order(work):
    with live.session(work) as (_, units):
        started = units.started("default.target")
        order = units.order(started)
        first = units.predecessors(started)
        return {"units": len(order), "order": order,
                "violations": [[name, other] for name in order for other in sorted(first[name])
                               if order.index(other) > order.index(name)]}


@ticket.contrasting("Let two services each wait for the other.",
                    expected="Report the actual cycle rather than waiting indefinitely.",
                    require={"problems": [{"code": "ordering-loop", "at": "/", "subject": None,
                                           "related": ["account-check.service", "user-sessions.service",
                                                       "account-check.service"]}]}, inputs=live.INPUTS)
def two_service_loop(work):
    def loop(files, _links):
        files[f"{live.SYSTEM}/account-check.service"] = "[Unit]\nAfter=user-sessions.service\n[Service]\nExecStart=/usr/bin/true\n"
        files["etc/systemd/system/user-sessions.service.d/check.conf"] = \
            "[Unit]\nRequires=account-check.service\nAfter=account-check.service\n"
    with live.session(work, loop) as (policy, units):
        return {"problems": live.found(check_logins(policy, units))}
