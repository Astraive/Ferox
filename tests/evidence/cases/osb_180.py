"""OSB-180: the choice between two consoles follows the policy, not the order of the devices."""
import evidence
import terminal_fixture as terminal
from ferox_image.live_terminal import boot_stages, select

ticket = evidence.Ticket("OSB-180", "Multi-console decision trace",
                         limits=("Applies the documented rule to lists of devices. The guests with both consoles and "
                                 "with only one are in the receipts in tests/boot/observed.",))


def decide(work, present):
    stages = boot_stages(work)["uefi"]
    line = " ".join(f"console={stage.device}" + (f",{stage.speed}" if stage.speed else "") for stage in stages)
    return select(terminal.policy(work), line, present)


BOTH = {"interactive": "ttyS0", "alsoInteractive": ["tty1"], "state": "primary"}


@ticket.reference("Offer the screen and the serial port.",
                  expected="Document the primary interactive route and secondary output.",
                  require={"decision": BOTH}, inputs=terminal.INPUTS)
def both_consoles(work):
    return {"decision": decide(work, ["tty0", "ttyS0"])}


@ticket.contrasting("Offer the same devices in the opposite order, and then none of them.",
                    expected="The selected endpoint does not drift with device order.",
                    require={"reversed": BOTH, "none": {"interactive": None, "alsoInteractive": [], "state": "blocked"}},
                    inputs=terminal.INPUTS)
def reversed_order(work):
    return {"reversed": decide(work, ["ttyS0", "tty0"]), "none": decide(work, ["hvc0"])}
