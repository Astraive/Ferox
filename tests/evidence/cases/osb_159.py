"""OSB-159: every place that a live session writes has an owner and a lifetime."""
import evidence
import live_fixture as live
from ferox_image.live_state import check_writers, decode, writers

ticket = evidence.Ticket(
    "OSB-159", "Runtime write policy",
    limits=("The writers come from a made-up unit tree. The files that a running guest wrote are in the receipts in "
            "tests/boot/observed.",))
POLICY = "image/live-state.json"


@ticket.reference("Look up shell history, a temporary file and the state of a service.",
                  expected="Each path has a named owner and retention class.",
                  require={"places": {
                      "/home/live/.bash_history": ["live", "power-off"], "/tmp/work": ["whoever writes", "power-off"],
                      "/var/lib/clock": ["the services", "power-off"]}, "problems": []},
                  inputs=(POLICY, *live.INPUTS))
def known_writers(work):
    policy = decode((work / "live-state.json").read_bytes())

    def add(files, _links):
        files[f"{live.SYSTEM}/clock.service"] += "StateDirectory=clock\n"
    with live.session(work, add) as (_, units):
        written, made = writers(units)
        found = {**written, **made, "/home/live/.bash_history": "bash", "/tmp/work": "a program"}
    entries = {path: policy.paths[policy.place(path)] for path in found}
    return {"places": {path: [entry["owner"], entry["retention"]] for path, entry in entries.items()},
            "problems": live.found(check_writers(policy, found))}


@ticket.contrasting("Add a service that writes below /opt and into a new directory of /var, neither of which has a recorded place.",
                    expected="Report the unresolved path before packing.",
                    require={"problems": [{"code": "unmapped-writer", "at": "/opt/spool", "subject": "log.service",
                                           "related": []},
                                          {"code": "unmapped-writer", "at": "/var/queue", "subject": "tmpfiles.d/queue.conf",
                                           "related": []}]}, inputs=(POLICY, *live.INPUTS))
def unmapped_writer(work):
    policy = decode((work / "live-state.json").read_bytes())

    def add(files, _links):
        files[f"{live.SYSTEM}/log.service"] += "ReadWritePaths=/opt/spool\n"
        files["usr/lib/tmpfiles.d/queue.conf"] = "d /var 0755 - - -\nd /var/queue 0755 - - -\n"
    with live.session(work, add) as (_, units):
        return {"problems": live.found(check_writers(policy, *writers(units)))}


@ticket.contrasting("Let writers name /usr, /usr/lib and /var as a whole, where only parts of them have a recorded place.",
                    expected="Report the unresolved path before packing.",
                    require={"problems": [
                        {"code": "unmapped-writer", "at": "/usr", "subject": "log.service", "related": []},
                        {"code": "unmapped-writer", "at": "/usr/lib", "subject": "tmpfiles.d/library.conf", "related": []},
                        {"code": "unmapped-writer", "at": "/var", "subject": "tmpfiles.d/clean.conf", "related": []}]},
                    inputs=(POLICY, *live.INPUTS))
def parent_of_places(work):
    policy = decode((work / "live-state.json").read_bytes())

    def add(files, _links):
        files[f"{live.SYSTEM}/log.service"] += "ReadWritePaths=/usr\n"
        files["usr/lib/tmpfiles.d/library.conf"] = "d /usr/lib 0755 - - -\nC+ /usr/lib - - - - /usr/share/factory/lib\n"
        files["usr/lib/tmpfiles.d/clean.conf"] = "d /usr 0755 - - -\nd /var 0755 - - 10d\n"
    with live.session(work, add) as (_, units):
        return {"problems": live.found(check_writers(policy, *writers(units)))}


@ticket.contrasting("Let tmpfiles.d give an existing parent of listed places another mode, and empty another one by age. A third "
                    "line repeats the mode that its directory has.",
                    expected="Report the two that change something.",
                    require={"problems": [
                        {"code": "unmapped-writer", "at": "/opt", "subject": "tmpfiles.d/changes.conf", "related": []},
                        {"code": "unmapped-writer", "at": "/usr/lib", "subject": "tmpfiles.d/changes.conf", "related": []}]},
                    inputs=(POLICY, *live.INPUTS))
def changed_parent(work):
    policy = decode((work / "live-state.json").read_bytes())

    def add(files, _links):
        files["usr/lib/tmpfiles.d/changes.conf"] = "d /usr/lib 0777 - - -\ne /opt - - - 10d\nd /usr 0755 - - -\n"
    with live.session(work, add) as (_, units):
        for name in ("usr", "usr/lib"):
            (units.root / name).chmod(0o755)
        return {"problems": live.found(check_writers(policy, *writers(units)))}
