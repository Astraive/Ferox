"""OSB-108: from when on the guest's console shows something."""
from dataclasses import replace

import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import early_boot, kernel

ticket = evidence.Ticket(
    "OSB-108", "Early console capability record",
    limits=(LIMIT, "This follows from the configuration. The first kernel line on the real port is in the direct start's receipt."))
DRIVER = "kernel/drivers/tty/serial/8250/8250.ko.zst"


@ticket.reference("Compare the serial console with the reviewed configuration.",
                  expected="Early output has an approved device path.",
                  require={"console": "ttyS0", "decision": "approved", "unobservable": [], "missing": []}, inputs=INPUTS)
def built_in_console(work):
    lab = open_lab(work)
    return early_boot.console_record(lab.policy, lab.review, "ttyS0", lab.places())


@ticket.contrasting("Provide the console's driver only as a module in the root.",
                    expected="Record the unobservable early interval and hold the row.",
                    require={"decision": "hold", "unobservable": [
                        "kernel", "console", "archive", "init", "drivers", "medium", "medium-file-system", "volatile-storage",
                        "root"]}, inputs=INPUTS)
def console_from_the_root(work):
    lab = open_lab(work)
    late = kernel.Facility("serial-console", "The same port, with its driver as a module.", {"CONFIG_SERIAL_8250": "m"},
                           {"CONFIG_SERIAL_8250": DRIVER})
    review = replace(lab.review, facilities=tuple(late if item.id == late.id else item for item in lab.review.facilities))
    places = replace(lab.places(), options=lab.options | {"CONFIG_SERIAL_8250": "m"}, root=lab.places().root | {DRIVER})
    return early_boot.console_record(lab.policy, review, "ttyS0", places)
