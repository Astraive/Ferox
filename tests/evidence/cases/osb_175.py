"""OSB-175: no login waits for a network connection."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_logins

ticket = evidence.Ticket(
    "OSB-175", "Offline dependency trace",
    limits=("A made-up unit tree. A start of the real image without a network interface is in tests/boot/observed.",))


@ticket.reference("Trace everything that the login waits for.",
                  expected="The terminal path completes using local prerequisites.",
                  require={"networkWaits": [], "problems": []}, inputs=live.INPUTS)
def local_prerequisites(work):
    with live.session(work) as (policy, units):
        waits = units.waits_for(policy.logins[0], units.started("default.target"))
        return {"waitsFor": waits, "networkWaits": [name for name in waits if "online" in name],
                "problems": live.found(check_logins(policy, units))}


@ticket.contrasting("Add a remote set-up step that has to finish before logins open.",
                    expected="Report the blocking edge before approving the service graph.",
                    require={"problems": [
                        {"code": "login-waits-for-network", "at": "/remote-setup.service", "subject": "getty@tty1.service",
                         "related": ["user-sessions.service", "remote-setup.service", "network-online.target"]}]},
                    inputs=live.INPUTS)
def remote_setup(work):
    def add(files, links):
        files[f"{live.SYSTEM}/network-online.target"] = "[Unit]\nDescription=A connection is there\n"
        files[f"{live.SYSTEM}/remote-setup.service"] = (
            "[Unit]\nRequires=network-online.target\nAfter=network-online.target\nBefore=user-sessions.service\n"
            "[Service]\nType=oneshot\nExecStart=/usr/bin/true\n")
        links["etc/systemd/system/multi-user.target.wants/remote-setup.service"] = \
            "/usr/lib/systemd/system/remote-setup.service"
    with live.session(work, add) as (policy, units):
        return {"problems": live.found(check_logins(policy, units))}
