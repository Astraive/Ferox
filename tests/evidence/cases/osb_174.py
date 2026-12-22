"""OSB-174: every start through a socket, a timer or the message bus has a recorded purpose."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_starts

ticket = evidence.Ticket("OSB-174", "Indirect activation map",
                         limits=("A made-up unit tree. The map of the real image is in tests/boot/observed/services.json.",))


@ticket.reference("List what can start later without being enabled itself.",
                  expected="Every indirectly started unit has a recorded purpose.",
                  require={"map": {"cleanup.service": ["cleanup.timer"], "clock.service": ["bus:org.example.Clock"],
                                   "log.service": ["log.socket"]}, "withoutPurpose": [], "problems": []},
                  inputs=live.INPUTS)
def activation_map(work):
    with live.session(work) as (policy, units):
        found = units.indirect(units.started("default.target"))
        return {"map": found, "purposes": {name: policy.on_demand.get(name) for name in found},
                "withoutPurpose": sorted(found.keys() - policy.on_demand.keys()),
                "problems": live.found(check_starts(policy, units))}


@ticket.contrasting("Add a timer that would start an optional background service a day later.",
                    expected="Report the unexpected activation route.",
                    require={"problems": [
                        {"code": "unapproved-start", "at": "/timers.target", "subject": "report.timer", "related": []},
                        {"code": "unapproved-trigger", "at": "/report.timer", "subject": "report.service",
                         "related": ["report.timer"]}]}, inputs=live.INPUTS)
def dormant_timer(work):
    def add(files, links):
        files[f"{live.SYSTEM}/report.timer"] = "[Timer]\nOnActiveSec=1d\n"
        files[f"{live.SYSTEM}/report.service"] = "[Service]\nExecStart=/usr/bin/true\n"
        links["etc/systemd/system/timers.target.wants/report.timer"] = "/usr/lib/systemd/system/report.timer"
    with live.session(work, add) as (policy, units):
        return {"problems": live.found(check_starts(policy, units))}
