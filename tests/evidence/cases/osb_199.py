"""OSB-199: that a package brings a service and that the service starts are two things."""
import evidence
import live_fixture as live
from ferox_image.live_session import check_starts, service_states

ticket = evidence.Ticket(
    "OSB-199", "Service enablement delta",
    limits=("A made-up unit tree. Every build makes the same table of the real root, with the package that brings each unit, and "
            "stops when something starts that image/live-session.json does not explain.",))
OPTIONAL = "remote-helper.service"


def table(work, links) -> dict:
    def edit(files, present):
        files[f"{live.SYSTEM}/{OPTIONAL}"] = "[Unit]\nDescription=An optional service of a package that is there\n"
        present |= links
    with live.session(work, edit) as (policy, units):
        states = service_states(policy.system, units)
        return {"states": states, "problems": live.found(check_starts(policy.system, units)),
                "optional": states[OPTIONAL], "withoutReason": sorted(name for name, row in states.items()
                                                                       if row["state"] in ("enabled", "on demand") and not row["reason"])}


@ticket.reference("Compare the units that packages bring, an optional one among them, with those that start.",
                  expected="Each activation is separately justified.",
                  require={"optional": {"state": "installed"}, "withoutReason": [], "problems": []}, inputs=live.INPUTS)
def installed_only(work):
    return table(work, {})


@ticket.contrasting("Enable the optional unit with nothing but a link, as a preset does. No package is added.",
                    expected="Expose the activation even when no package was added.",
                    require={"withoutReason": [OPTIONAL], "problems": [
                        {"code": "unapproved-start", "at": "/multi-user.target", "subject": OPTIONAL, "related": []}]}, inputs=live.INPUTS)
def enabled_by_a_link(work):
    return table(work, {f"etc/systemd/system/multi-user.target.wants/{OPTIONAL}": f"/{live.SYSTEM}/{OPTIONAL}"})
