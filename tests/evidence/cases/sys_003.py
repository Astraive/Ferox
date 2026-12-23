"""SYS-003: modules and firmware belong to the one selected kernel, and optional firmware stays out."""
import evidence
from early_fixture import INPUTS, LIMIT, module, open_lab, zstd
from ferox_image import modules

ticket = evidence.Ticket(
    "SYS-003", "Kernel, module and firmware inventory", limits=(LIMIT, "No claim about a physical device follows from it."))


@ticket.reference("Take the early modules of a matching tree, and sort the firmware.",
                  expected="Only approved, matching modules are admitted, and optional firmware is kept apart.",
                  require={"release": "7.3.8-arch1-1", "earlyFirmware": ["renesas_usb_fw.mem is in no package"],
                           "onlyInRoot": ["dm_bufio", "dm_mod", "dm_snapshot", "example_bus", "example_disk", "example_tune", "example_wifi"]}, inputs=INPUTS)
def matching_tree(work):
    lab = open_lab(work)
    early = lab.early
    ledger = modules.firmware_ledger(lab.tree.release, early, lab.files, {}, absent=lab.policy.absent_firmware)
    return {"release": lab.tree.release, "early": list(early.names),
            "onlyInRoot": sorted(lab.tree.files.keys() - set(early.names)),
            "earlyFirmware": [row["path"] or f"{row['name']} is in no package" for row in ledger]}


@ticket.contrasting("Put a module of another kernel in place of the disc reader's.",
                    expected="It fails early.",
                    require={"refused": [{"code": "foreign-module", "path": "/kernel~1drivers~1scsi~1sr_mod.ko.zst",
                                          "subject": "sr_mod", "related": ["7.3.8-arch1-1 SMP preempt mod_unload",
                                                                           "7.3.9-arch1-1 SMP preempt mod_unload"]}]},
                    inputs=INPUTS)
def module_of_another_kernel(work):
    lab = open_lab(work)
    lab.files[lab.base + "kernel/drivers/scsi/sr_mod.ko.zst"] = zstd(module(
        {"depends": ["cdrom"], "vermagic": ["7.3.9-arch1-1 SMP preempt mod_unload"]}))
    return {"refused": evidence.refusals(lambda: lab.early)}


@ticket.contrasting("Replace the whole module directory with one of another build and the same name.",
                    expected="It fails early.",
                    require={"refused": [{"code": "foreign-tree", "path": "/usr/lib/modules",
                                          "subject": "7.3.8-arch1-1", "related": ["7.3.8-arch1-1"]}]}, inputs=INPUTS)
def tree_of_another_build(work):
    lab = open_lab(work)
    lab.files[lab.base + "modules.order"] += b"kernel/example/another.o\n"
    return {"refused": evidence.refusals(lambda: lab.tree)}


@ticket.contrasting("Remove cdrom, which the disc reader needs at run time.", expected="It fails early.",
                    require={"codes": ["missing-dependency", "missing-support"]}, inputs=INPUTS)
def missing_dependency(work):
    lab = open_lab(work)
    del lab.files[lab.base + "kernel/drivers/cdrom/cdrom.ko.zst"]
    refused = evidence.refusals(lambda: lab.early)
    return {"codes": sorted({item["code"] for item in refused}), "refused": refused}


@ticket.contrasting("Let an early driver declare firmware that is only listed as optional.",
                    expected="Optional firmware does not enter the baseline unnoticed.",
                    require={"codes": ["misclassified-firmware"]}, inputs=INPUTS)
def optional_firmware(work):
    lab = open_lab(work)
    needs = modules.closure(lab.tree, [*lab.required, "example_wifi"])
    refused = evidence.refusals(lambda: modules.firmware_ledger(lab.tree.release, needs, lab.files, lab.packages,
                                                                late=["example/wifi-2.bin"], absent=lab.policy.absent_firmware))
    return {"codes": [item["code"] for item in refused], "refused": refused}
