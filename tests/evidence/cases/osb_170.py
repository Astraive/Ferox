"""OSB-170: nothing in the default start opens a remote way in."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_starts

ticket = evidence.Ticket(
    "OSB-170", "Default access surface inventory",
    limits=("A made-up unit tree. The inventory of the real image is tests/boot/observed/services.json, and the "
            "listening addresses of a running guest are in the receipts beside it.",))


@ticket.reference("List what starts and what can be triggered in the reviewed tree.",
                  expected="The baseline exposes only approved local access.",
                  require={"problems": []}, inputs=live.INPUTS)
def local_only(work):
    with live.session(work) as (policy, units):
        started = units.started("default.target")
        return {"starts": sorted(started), "triggers": units.indirect(started),
                "problems": live.found(check_starts(policy, units))}


@ticket.contrasting("Enable a socket that offers a remote shell.",
                    expected="Flag the activation before packaging.",
                    require={"problems": [
                        {"code": "unapproved-start", "at": "/sockets.target", "subject": "sshd.socket", "related": []},
                        {"code": "remote-listener", "at": "/sshd.socket", "subject": "sshd.socket", "related": []},
                        {"code": "unapproved-trigger", "at": "/sshd.socket", "subject": "sshd@.service",
                         "related": ["sshd.socket"]}]}, inputs=live.INPUTS)
def remote_shell(work):
    def enable(files, links):
        files[f"{live.SYSTEM}/sshd.socket"] = "[Socket]\nListenStream=22\nAccept=yes\n"
        files[f"{live.SYSTEM}/sshd@.service"] = "[Service]\nExecStart=-/usr/bin/sshd -i\n"
        links["etc/systemd/system/sockets.target.wants/sshd.socket"] = "/usr/lib/systemd/system/sshd.socket"
    with live.session(work, enable) as (policy, units):
        return {"problems": live.found(check_starts(policy, units))}
