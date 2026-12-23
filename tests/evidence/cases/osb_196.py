"""OSB-196: every file that no package brings has a producer, and an extra startup unit is seen before the packing."""
import evidence
from root_fixture import INPUTS, LIMIT, Lab, found

ticket = evidence.Ticket("OSB-196", "Configuration side-effect inventory",
                         limits=(LIMIT, "image/root-files.json has the producers of the real root."))
WANTS = "etc/systemd/system/multi-user.target.wants"


@ticket.reference(
    "Account for what the steps of the build left in the root.", expected="Every generated file maps to its producer.", require={
        "found": [], "producers": {
            ".": "mkarchiso", "etc/ld.so.cache": "ldconfig", f"{WANTS}/console.service": "systemctl preset",
            "var/lib/pacman/local/ALPM_DB_VERSION": "pacman"
        }
    }, inputs=INPUTS)
def known_steps(work):
    ledger, problems = Lab(work).account()
    made = {path: row for path, row in ledger.items() if row["by"] == "build"}
    return {"found": found(problems), "producers": {path: row["producer"] for path, row in made.items()}, "inventory": made}


@ticket.contrasting("Let a step enable a second unit, which a package of the root has brought all along.",
                    expected="Flag the side effect before packing.",
                    require={"found": [{"code": "unknown-path", "at": f"/{WANTS}/check-disk.timer",
                                        "related": []}]}, inputs=INPUTS)
def extra_unit(work):
    def edit(data):
        data["generated"][f"{WANTS}/check-disk.timer"] = {"link": "/usr/lib/systemd/system/check-disk.timer"}
    return {"found": found(Lab(work, edit).account()[1])}
