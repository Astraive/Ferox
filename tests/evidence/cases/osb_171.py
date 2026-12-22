"""OSB-171: the default target leads to a local terminal."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_logins

ticket = evidence.Ticket("OSB-171", "Default target graph",
                         limits=("A made-up unit tree. The build runs the same check on the image's own units.",))


def route(units, name):
    started, chain = units.started("default.target"), [name]
    while name in started and started[name].source:
        name = started[name].source
        chain.append(name)
    return chain[::-1]


@ticket.reference("Expand the default target through its dependencies.",
                  expected="A usable local session is a required endpoint.",
                  require={"route": ["multi-user.target", "getty.target", "getty@tty1.service"], "problems": []},
                  inputs=live.INPUTS)
def terminal_target(work):
    with live.session(work) as (policy, units):
        return {"route": route(units, policy.logins[0]), "problems": live.found(check_logins(policy, units))}


@ticket.contrasting("Make a display manager the only unit that starts the login.",
                    expected="Report the mandatory desktop dependency.",
                    require={"problems": [
                        {"code": "default-target", "at": "/default.target", "subject": "graphical.target", "related": []},
                        {"code": "desktop-required", "at": "/display-manager.service", "subject": "getty@tty1.service",
                         "related": ["display-manager.service"]},
                        {"code": "desktop-required", "at": "/graphical.target", "subject": "getty@tty1.service",
                         "related": ["graphical.target"]}]}, inputs=live.INPUTS)
def only_a_desktop(work):
    def desktop(files, links):
        files[f"{live.SYSTEM}/graphical.target"] = "[Unit]\nRequires=display-manager.service\n"
        files[f"{live.SYSTEM}/display-manager.service"] = "[Unit]\nWants=getty.target\n[Service]\nExecStart=/usr/bin/true\n"
        links["etc/systemd/system/default.target"] = "/usr/lib/systemd/system/graphical.target"
    with live.session(work, desktop) as (policy, units):
        return {"route": route(units, policy.logins[0]), "problems": live.found(check_logins(policy, units))}
