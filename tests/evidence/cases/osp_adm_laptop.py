"""OSP-ADM-LAPTOP: what has to be seen on a laptop itself, before one is chosen."""
import evidence
from target_fixture import LIMIT, TABLE, admit, asked, functions, receipt, table

ticket = evidence.Ticket("OSP-ADM-LAPTOP", "platform-adm-laptop", limits=(LIMIT,))


@ticket.reference("List what a laptop has to show, and look for a chosen device.",
                  expected="Display, input, network, audio and power are each named, and no device is chosen.",
                  require={"needed": ["audio", "internal-display", "internal-input", "suspend-and-battery", "wireless-network"],
                           "machine": [], "status": "proposed"}, inputs=(TABLE,))
def five_functions(work):
    known = table(work)
    chosen = known["targets"]["laptop-1"]
    return {"needed": functions(known, "laptop", needed=True), "machine": list(chosen["machine"]), "status": chosen["status"]}


@ticket.contrasting("In a copy, admit a made-up laptop, and offer a receipt of a guest for its suspend and its panel.",
                    expected="Both are refused, and both functions stay Not run.",
                    require={"suspend": "wrong-modality", "display": "wrong-modality", "withoutReceipt": "Not run",
                             "guestAsLaptop": "not-covered"}, inputs=(TABLE,))
def guest_is_no_laptop(work):
    known = table(work, lambda document: admit(document, "laptop-1", "Example Laptop 1", "revision A"))

    def guest(name):
        return receipt("laptop-1", f"LAPTOP/{name}", "vm", "Example Laptop 1, revision A, as a guest")
    return {"suspend": asked(known, "laptop-1", "suspend-and-battery", guest("suspend-and-battery")),
            "display": asked(known, "laptop-1", "internal-display", guest("internal-display")),
            "withoutReceipt": asked(known, "laptop-1", "suspend-and-battery"),
            "guestAsLaptop": asked(known, "x86_64-qemu-uefi-kvm-optical", "suspend")}
