"""OSB-119: what may wait until the root is mounted."""
import evidence
from early_fixture import INPUTS, LIMIT, open_lab
from ferox_image import modules

ticket = evidence.Ticket(
    "OSB-119", "Firmware timing comparison",
    limits=(LIMIT, "The baseline is what the first start needs. The image's root also has five vendors' firmware packages; "
            "each has its reason under firmware.late in image/early-boot.json."))


@ticket.reference("Classify the firmware of a wireless adapter.",
                  expected="Keep it outside the minimal boot payload with an explicit disposition.",
                  require={"earlyFiles": [], "inInitramfs": [], "users": ["example_wifi"],
                           "disposition": "Wi-Fi, graphics, Bluetooth and sound of the running system."}, inputs=INPUTS)
def wireless_firmware(work):
    lab = open_lab(work)
    users = [name for name in lab.tree.files if "example/wifi-2.bin" in lab.tree.module(name).info.get("firmware", ())]
    ledger = modules.firmware_ledger(lab.tree.release, lab.early, lab.files, {}, late=["example/wifi-2.bin"],
                                     absent=lab.policy.absent_firmware)
    return {"earlyFiles": [row["name"] for row in ledger if row["path"]],
            "inInitramfs": [name for name in lab.members() if name.startswith(modules.FIRMWARE)], "users": users,
            "disposition": lab.policy.late_firmware["linux-firmware-intel"]}


@ticket.contrasting("Call the firmware of an early disk driver optional.",
                    expected="Reject the classification when its first consumer is an early driver.",
                    require={"refused": [{"code": "misclassified-firmware", "path": "/example~1disk-2.bin",
                                          "subject": "example/disk-2.bin", "related": ["example_disk"]}]}, inputs=INPUTS)
def early_firmware_called_optional(work):
    lab = open_lab(work)
    needs = modules.closure(lab.tree, ["example_disk"])
    return {"refused": evidence.refusals(lambda: modules.firmware_ledger(
        lab.tree.release, needs, lab.files, lab.packages, late=["example/disk-2.bin"]))}
