"""SYS-001: the first virtual targets are traced to kernel facilities; an unmeasured device is not."""
import evidence
from ferox_image.kernel import (bound_configuration, decode_baseline, decode_review, explain, locked_kernel,
                                read_differences, trace)
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "SYS-001", "Kernel source and initial configuration of the first image",
    limits=("The accepted decision is docs/architecture/kernel-baseline.md. This case walks through its records; it starts no "
            "kernel.",
            "The virtual machine results named by each target are in the receipts of that workflow run.",
            "A driver in the configuration is not support for a device. No physical device was tested."))
INPUTS = ("image/inputs.lock.json", *(f"image/kernel/{name}" for name in
                                      ("baseline.json", "config.x86_64", "config-differences.txt", "review.json")))


@ticket.reference("Walk each virtual target through the declared kernel inputs.",
                  expected="Known target entries are traceable.",
                  require={"kernel": "sha256:2c9f4ee952d896612d1ed42837e388028339443666916f5dc0c3574c5683c121",
                           "states": {"x86_64-qemu-bios-kvm-optical": "traceable",
                                      "x86_64-qemu-uefi-kvm-optical": "traceable",
                                      "x86-64-qemu-bios-kvm": "traceable",
                                      "x86-64-qemu-uefi-kvm": "traceable"}}, inputs=INPUTS)
def virtual_targets(work):
    baseline = decode_baseline((work / "baseline.json").read_bytes())
    review = decode_review((work / "review.json").read_bytes())
    options = bound_configuration(baseline, (work / "config.x86_64").read_bytes())
    rows = {target.id: trace(review, options, target.id) for target in review.targets}
    return {"kernel": locked_kernel(baseline, decode((work / "inputs.lock.json").read_bytes())).digest,
            "configuration": baseline.configuration.digest,
            "states": {name: row["state"] for name, row in rows.items()}, "targets": rows,
            "openQuestions": [row["question"] for row in review.open]}


@ticket.contrasting("Ask for a laptop with an Intel Wi-Fi card, whose driver is in the configuration.",
                    expected="Real device coverage stays explicitly unverified.",
                    require={"state": "unverified", "driver": "m", "driverReason": "exclusion"}, inputs=INPUTS)
def unmeasured_device(work):
    baseline = decode_baseline((work / "baseline.json").read_bytes())
    review = decode_review((work / "review.json").read_bytes())
    options = bound_configuration(baseline, (work / "config.x86_64").read_bytes())
    reason = next(row for row in explain(read_differences((work / "config-differences.txt").read_bytes()), review)
                  if row.option == "CONFIG_IWLWIFI")
    return {**trace(review, options, "intel-laptop-wifi"), "driver": options["CONFIG_IWLWIFI"],
            "driverReason": reason.kind, "exclusion": reason.names[0]}
