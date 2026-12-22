"""OSB-113: the modules that early drivers cannot work without."""
import evidence
from early_fixture import INPUTS, LIMIT, module, open_lab, zstd
from ferox_image import modules

ticket = evidence.Ticket("OSB-113", "Early module closure", limits=(LIMIT,))


@ticket.reference("Resolve the disc reader and ISO 9660, which both need cdrom.",
                  expected="Include the shared object once before its consumers.",
                  require={"order": ["cdrom", "sr_mod", "isofs"], "users": {"cdrom": ["isofs", "sr_mod"]}}, inputs=INPUTS)
def shared_dependency(work):
    needs = modules.closure(open_lab(work).tree, ["sr_mod", "isofs"])
    return {"order": needs.names, "users": needs.users}


@ticket.contrasting("Remove a module that is needed two steps below the required driver.",
                    expected="Report the entire failing chain from the required driver.",
                    require={"refused": [{"code": "missing-dependency", "path": "/usb_storage", "subject": "usb_storage",
                                          "related": ["example_dock", "uas", "usb_storage"]}]}, inputs=INPUTS)
def missing_transitive_dependency(work):
    lab = open_lab(work)
    lab.files[lab.base + "kernel/example/example-dock.ko.zst"] = zstd(module({"depends": ["uas"]}))
    del lab.files[lab.base + "kernel/drivers/usb/storage/usb-storage.ko.zst"]
    return {"refused": evidence.refusals(lambda: modules.closure(lab.tree, ["example_dock"]))}
