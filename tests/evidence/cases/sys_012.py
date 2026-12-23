"""SYS-012: the packages, commands and services of the root in one sheet, and what is extra is named."""
from dataclasses import replace

import evidence
import live_fixture as live
from ferox_image import native_root
from ferox_image.live_session import check_starts, service_states
from ferox_image.lock import decode
from ferox_image.root_files import baseline, check_packages, records
from root_fixture import INPUTS, LIMIT, Lab

LOCK = "image/inputs.lock.json"
ticket = evidence.Ticket(
    "SYS-012", "Package and service baseline",
    limits=(LIMIT, "The unit tree is another made-up one. contents.json.gz of every build has the sheet of the real root, and the receipt "
            "IMG-003/reviewed-root has the verdict about it.", "A small root says nothing about whether the product is ready."))


def steps_of(lab) -> list[dict]:
    from ferox_image.lock import Package
    packages = [Package("image", "core", name, package["version"], "x86_64", name, name, 1, "sha256:" + "0" * 64, ("MIT",), tuple(package["requires"]),
                        "unreviewed") for name, package in lab.packages.items()]
    return native_root.plan(packages, ("bash", "disktools"))["steps"]


@ticket.reference("Sort the packages of the small root into requested ones and those that another one needs, with the owners of two commands and "
                  "the state of every unit.", expected="Every row has a reason, in one order.",
                  require={"requested": ["bash", "disktools"], "resolved": {"diskio": "disktools", "filesystem": "glibc", "glibc": "bash"},
                           "commands": {"bash": ["bash"], "resize-disk": ["disktools"]}, "sorted": True,
                           "enabledWithoutReason": []}, inputs=(*INPUTS, *live.INPUTS))
def sheet(work):
    lab = Lab(work)
    with live.session(work) as (policy, units):
        tables = {"system": service_states(policy.system, units)}
    rows = baseline(steps_of(lab), lab.account()[0], lab.rows, ("resize-disk", "bash"), ("/usr/bin",), tables)
    listed = "the list of the profile"
    return {"requested": [name for name, row in rows["packages"].items() if row["for"] == listed],
            "resolved": {name: row["for"] for name, row in rows["packages"].items() if row["for"] != listed},
            "commands": {name: row["from"] for name, row in rows["commands"].items()},
            "sorted": all(list(part) == sorted(part) for part in rows.values()),
            "enabledWithoutReason": [name for name, row in rows["services"].items() if row["state"] == "enabled" and not row["reason"]],
            "sheet": rows}


@ticket.contrasting("Put a package into the root that the lock does not have, and start a service of a profile.",
                    expected="Each produces a named delta, and neither is silently accepted.",
                    require={"package": [["package-mismatch", "profile-tools"]],
                             "service": [{"code": "unapproved-start", "at": "/multi-user.target", "subject": "ferox-profile.service", "related": []}]},
                    inputs=(LOCK, *INPUTS, *live.INPUTS))
def two_extras(work):
    lab = Lab(work)
    lock = decode((work / "inputs.lock.json").read_bytes())
    model = lock.packages[0]
    approved = replace(lock, packages=tuple(replace(model, target="image", name=name, version=package["version"]) for name, package in lab.packages.items()))

    def installed(root):
        for name, version in (*((name, package["version"]) for name, package in lab.packages.items()), ("profile-tools", "1-1")):
            (root / f"var/lib/pacman/local/{name}-{version}").mkdir(parents=True)
            (root / f"var/lib/pacman/local/{name}-{version}/desc").write_text("")
        assert records(root) == {}
        return [[item.code, item.subject] for item in check_packages(root, approved)]

    def enable(files, links):
        files[f"{live.SYSTEM}/ferox-profile.service"] = "[Unit]\nDescription=A selected profile\n"
        links["etc/systemd/system/multi-user.target.wants/ferox-profile.service"] = f"/{live.SYSTEM}/ferox-profile.service"
    with live.session(work, enable) as (policy, units):
        return {"package": lab.on_disk(installed), "service": live.found(check_starts(policy.system, units))}
