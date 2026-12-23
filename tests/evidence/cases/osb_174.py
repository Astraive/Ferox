"""OSB-174: every start through a socket, a timer or the message bus has a recorded purpose."""
from dataclasses import replace

import evidence
import live_fixture as live
from ferox_image.live_session import user_units_of

ticket = evidence.Ticket("OSB-174", "Indirect activation map",
                         limits=("A made-up unit tree. The map of the real image is in tests/boot/observed/services.json.",))


@ticket.reference("List what can start later without being enabled itself.",
                  expected="Every indirectly started unit has a recorded purpose.",
                  require={"map": {"cleanup.service": ["cleanup.timer"], "clock.service": ["bus:org.example.Clock"],
                                   "log.service": ["log.socket"]},
                           "userMap": {"agent.service": ["agent.socket"]}, "withoutPurpose": [], "problems": []},
                  inputs=live.INPUTS)
def activation_map(work):
    with live.session(work) as (policy, units):
        found = units.indirect(units.started("default.target"))
        user_units = user_units_of(policy, units.root)
        user_found = user_units.indirect(user_units.started("default.target"))
        purposes = {**policy.system.on_demand, **policy.user.on_demand}
        return {"map": found, "userMap": user_found,
                "purposes": {name: purposes.get(name) for name in (*found, *user_found)},
                "withoutPurpose": sorted({*found, *user_found} - purposes.keys()),
                "problems": live.start_problems(policy, units)}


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
        return {"problems": live.start_problems(policy, units)}


@ticket.contrasting("Enable a timer and a listening socket for the manager of every user who logs in.",
                    expected="Report the unexpected activation route.",
                    require={"problems": [
                        {"code": "unapproved-start", "at": "/user/sockets.target", "subject": "share.socket", "related": []},
                        {"code": "unapproved-start", "at": "/user/timers.target", "subject": "report.timer", "related": []},
                        {"code": "remote-listener", "at": "/user/share.socket", "subject": "share.socket", "related": []},
                        {"code": "unapproved-trigger", "at": "/user/report.timer", "subject": "report.service",
                         "related": ["report.timer"]},
                        {"code": "unapproved-trigger", "at": "/user/share.socket", "subject": "share.service",
                         "related": ["share.socket"]}]}, inputs=live.INPUTS)
def user_units(work):
    def add(files, links):
        files[f"{live.USER}/report.timer"] = "[Timer]\nOnActiveSec=1d\n"
        files[f"{live.USER}/share.socket"] = "[Socket]\nListenStream=0.0.0.0:2222\n"
        for name in ("report", "share"):
            files[f"{live.USER}/{name}.service"] = "[Service]\nExecStart=/usr/bin/true\n"
        links["etc/systemd/user/timers.target.wants/report.timer"] = "/usr/lib/systemd/user/report.timer"
        links["etc/systemd/user/sockets.target.wants/share.socket"] = "/usr/lib/systemd/user/share.socket"
    with live.session(work, add) as (policy, units):
        return {"problems": live.start_problems(policy, units)}


@ticket.contrasting("Name a program that starts when an approved service fails.",
                    expected="Report the unexpected activation route.",
                    require={"problems": [
                        {"code": "unapproved-trigger", "at": "/log.service", "subject": "report-failure@log.service",
                         "related": ["log.service"]}]}, inputs=live.INPUTS)
def on_failure(work):
    def add(files, _links):
        files["etc/systemd/system/log.service.d/report.conf"] = "[Unit]\nOnFailure=report-failure@%N.service\n"
        files[f"{live.SYSTEM}/report-failure@.service"] = "[Service]\nExecStart=/usr/bin/true\n"
    with live.session(work, add) as (policy, units):
        return {"problems": live.start_problems(policy, units)}


HELPER = "program:/usr/bin/helper"


@ticket.contrasting("Add a program that the message bus starts itself, without a unit, to both managers' buses.",
                    expected="Report the unexpected activation route.",
                    require={"problems": [
                        {"code": "unapproved-trigger", "at": "/bus:org.example.Helper", "subject": HELPER,
                         "related": ["bus:org.example.Helper"]},
                        {"code": "unapproved-trigger", "at": "/user/bus:org.example.Helper", "subject": HELPER,
                         "related": ["bus:org.example.Helper"]}],
                             "problemsOnceReviewed": []}, inputs=live.INPUTS)
def bus_program(work):
    def add(files, _links):
        for place in ("system-services", "services"):
            files[f"usr/share/dbus-1/{place}/org.example.Helper.service"] = (
                "[D-BUS Service]\nName=org.example.Helper\nExec=/usr/bin/helper --serve\n")
    with live.session(work, add) as (policy, units):
        reviewed = replace(policy, **{name: replace(startup, on_demand={**startup.on_demand, HELPER: "Helps."})
                                      for name, startup in (("system", policy.system), ("user", policy.user))})
        return {"problems": live.start_problems(policy, units),
                "problemsOnceReviewed": live.start_problems(reviewed, units)}
