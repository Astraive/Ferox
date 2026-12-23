"""OSB-105: from the agreed controller to the boot medium."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import early_boot, modules

ticket = evidence.Ticket(
    "OSB-105", "Controller readiness graph",
    limits=(LIMIT, "That a driver takes a device's identifier does not show that a physical device works."))

SPECIAL = ("realtek", "usbat", "sddr09", "sddr55", "alauda", "datafab", "jumpshot", "cypress", "freecom", "isd200", "onetouch",
           "karma")


@ticket.reference("Trace each virtual controller to the medium's file system.",
                  expected="Identify each required built-in feature or supplied early module.",
                  require={"providers": {
                      "optical-pc": {"ata_piix": "kernel/drivers/ata/ata_piix.ko.zst", "sr_mod": "kernel/drivers/scsi/sr_mod.ko.zst",
                                     "isofs": "kernel/fs/isofs/isofs.ko.zst"},
                      "optical-q35": {"ahci": "built in", "sr_mod": "kernel/drivers/scsi/sr_mod.ko.zst",
                                      "isofs": "kernel/fs/isofs/isofs.ko.zst"},
                      "usb-drive": {"xhci_pci": "built in",
                                    "xhci_pci_renesas": "kernel/drivers/usb/host/xhci-pci-renesas.ko.zst", "usb_storage": "kernel/drivers/usb/storage/usb-storage.ko.zst",
                                    "uas": "kernel/drivers/usb/storage/uas.ko.zst", "sd_mod": "built in",
                                    "isofs": "kernel/fs/isofs/isofs.ko.zst"},
                      "usb-special-drive": {f"ums_{name}": f"kernel/drivers/usb/storage/ums-{name}.ko.zst" for name in SPECIAL}
                      | {"sd_mod": "built in", "isofs": "kernel/fs/isofs/isofs.ko.zst"}}}, inputs=INPUTS)
def agreed_controllers(work):
    lab = open_lab(work)
    graphs = [early_boot.controller_graph(transport, lab.tree) for transport in lab.policy.transports]
    return {"providers": {graph["transport"]: {link["driver"]: link["provider"] for link in graph["path"]} for graph in graphs},
            "graphs": graphs}


@ticket.contrasting("Leave the IDE controller's driver out.",
                    expected="Report the missing capability before media probing.",
                    require={"refused": [{"code": "missing-capability", "path": "/transports/optical-pc", "subject": "ata_piix",
                                          "related": ["pci:v00008086d00007010sv00001AF4sd00001100bc01sc01i80"]}]}, inputs=INPUTS)
def no_controller_driver(work):
    lab = open_lab(work)
    files = {name: data for name, data in lab.files.items() if not name.endswith("/ata_piix.ko.zst")}
    tree = modules.select_tree(files, files.__getitem__, lab.build)
    transport = next(item for item in lab.policy.transports if item.id == "optical-pc")
    return {"refused": evidence.refusals(lambda: early_boot.controller_graph(transport, tree))}
