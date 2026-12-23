"""OSB-118: firmware that an early driver asks for."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket(
    "OSB-118", "Firmware dependency ledger",
    limits=(LIMIT, "The review status is made up here. In the input lock, every firmware package is still unreviewed.",
            "In the reviewed kernel, the microcode is the only early resource. One early driver, xhci_pci_renesas, declares a file "
            "that no image package has; that a controller with its own ROM works without it was not tried."))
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


@ticket.reference("Resolve the packed driver whose firmware no image package has.",
                  expected="The driver's need is not hidden: the ledger names the file, its consumer and the reviewed reason.",
                  require={"withoutFile": [["xhci_pci_renesas", "renesas_usb_fw.mem"]], "reasoned": True}, inputs=INPUTS)
def reviewed_absence(work):
    lab = open_lab(work)
    rows = modules.firmware_ledger(lab.tree.release, lab.early, lab.files, {}, absent=lab.policy.absent_firmware)
    return {"withoutFile": [[row["consumer"], row["name"]] for row in rows if row["path"] is None],
            "reasoned": all(row["reason"] for row in rows), "ledger": rows}


@ticket.contrasting("Pack the same driver without that reviewed reason, and keep a reason for a driver that is gone.",
                    expected="Report its exact consumer and block that target.",
                    require={"refused": [
                        {"code": "stale-disposition", "path": "/example~1gone.bin", "subject": "example/gone.bin",
                         "related": ["example_gone"]},
                        {"code": "missing-firmware", "path": "/renesas_usb_fw.mem", "subject": "renesas_usb_fw.mem",
                         "related": ["xhci_pci_renesas"]}]}, inputs=INPUTS)
def unreviewed_absence(work):
    lab = open_lab(work)
    return {"refused": evidence.refusals(lambda: modules.firmware_ledger(
        lab.tree.release, lab.early, lab.files, {}, absent={("example_gone", "example/gone.bin"): "no reason"}))}
