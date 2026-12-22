"""SYS-002: a kernel configuration and an initramfs that cover the way to the root and the console, and one that does not."""
import evidence
from early_fixture import INPUTS, LIMIT, TARGET, UEFI, open_lab
from ferox_image import early_boot

ticket = evidence.Ticket(
    "SYS-002", "Normalized requirement report",
    limits=(LIMIT, "The configuration is the reviewed one, and a changed copy of it. Nothing was started."))


def rows(report):
    return {row["stage"]: {option: item["provider"] for option, item in row["needs"].items()} for row in report["stages"]}


@ticket.reference("Compare the reviewed configuration and the early modules with what the two live targets need.",
                  expected="Every requirement is built in or a module in the initramfs, before its first use.",
                  require={"targets": [TARGET, UEFI], "consoles": {"ttyS0": "approved", "tty0": "approved"}}, inputs=INPUTS)
def reviewed_kernel(work):
    lab = open_lab(work)
    reports = [early_boot.sequence(lab.policy, lab.review, name, lab.places()) for name in early_boot.live_targets(lab.policy)]
    return {"targets": [report["target"] for report in reports], "report": {report["target"]: rows(report) for report in reports},
            "consoles": {name: early_boot.console_record(lab.policy, lab.review, name, lab.places())["decision"]
                         for name in lab.policy.consoles}}


@ticket.contrasting("Disable the serial console and SquashFS's zstd decoder, and leave the optical drive's module out.",
                    expected="Each missing dependency is named with its stage and target before an image is assembled.",
                    require={"missing": ["CONFIG_BLK_DEV_SR", "CONFIG_SERIAL_8250_CONSOLE", "CONFIG_SQUASHFS_ZSTD"]},
                    inputs=INPUTS)
def incomplete_kernel(work):
    lab = open_lab(work)
    options = lab.options | {"CONFIG_SERIAL_8250_CONSOLE": "n", "CONFIG_SQUASHFS_ZSTD": "n"}
    modules = {item.path for item in lab.early.modules if item.name != "sr_mod"}
    places = early_boot.Places(options, frozenset(modules))
    refused = evidence.refusals(lambda: early_boot.sequence(lab.policy, lab.review, TARGET, places))
    return {"missing": sorted(item["subject"] for item in refused if item["code"] == "missing-capability"), "refused": refused}


@ticket.contrasting("Ask for a target that was never reviewed.", expected="It is reported as unsupported, not as passed.",
                    require={"refused": [{"code": "unsupported-target", "path": "/targets", "subject": "aarch64-qemu",
                                          "related": []}]}, inputs=INPUTS)
def unknown_target(work):
    lab = open_lab(work)
    return {"refused": evidence.refusals(lambda: early_boot.sequence(lab.policy, lab.review, "aarch64-qemu", lab.places()))}
