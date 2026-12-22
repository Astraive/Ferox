"""OSB-118: firmware that an early driver asks for."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket(
    "OSB-118", "Firmware dependency ledger",
    limits=(LIMIT, "The review status is made up here. In the input lock, every firmware package is still unreviewed.",
            "No early module of the reviewed kernel declares firmware; the microcode is the only early resource."))
NAME = "example/disk-2.bin"


@ticket.reference("Resolve the firmware of an early disk driver.",
                  expected="Each required resource has an origin, digest and review status.",
                  require={"ledger": [{"name": NAME, "consumer": "example_disk", "path": f"usr/lib/firmware/{NAME}",
                                       "digest": "sha256:7aad2bd2c7496c13be12fdc9bef1e0814fb52aec169fba989a8b3d227c3f459e", "package": "example-firmware 1-1", "review": "unreviewed"}]},
                  inputs=INPUTS)
def firmware_of_a_driver(work):
    lab = open_lab(work)
    origins = {path: {"package": owner, "review": "unreviewed"} for path, owner in lab.packages.items()}
    return {"ledger": modules.firmware_ledger(lab.tree.release, modules.closure(lab.tree, ["example_disk"]), lab.files, origins)}


@ticket.contrasting("Withhold that file.", expected="Report its exact consumer and block that target.",
                    require={"refused": [{"code": "missing-firmware", "path": "/example~1disk-2.bin", "subject": NAME,
                                          "related": ["example_disk"]}]}, inputs=INPUTS)
def withheld_firmware(work):
    lab = open_lab(work)
    del lab.files[f"usr/lib/firmware/{NAME}"]
    return {"refused": evidence.refusals(lambda: modules.firmware_ledger(
        lab.tree.release, modules.closure(lab.tree, ["example_disk"]), lab.files, {}))}
