"""OSP-ADM-CLAIM: what the first candidate may be tested on is not what Ferox may once run on."""
import evidence
from target_fixture import LIMIT, TABLE, asked, row, table

ticket = evidence.Ticket("OSP-ADM-CLAIM", "platform-adm-claim", limits=(LIMIT,))


@ticket.reference("Ask the table for a guest that the owner admitted and for a laptop that is only proposed.",
                  expected="The two are told apart, and neither is called supported.",
                  require={"guest": ["admitted", "first-candidate", "Not run"], "laptop": ["proposed", "long-term", "not-admitted"]},
                  inputs=(TABLE,))
def one_admitted_one_proposed(work):
    known = table(work)

    def seen(target, function):
        entry = known["targets"][target]
        return [entry["status"], known["classes"][entry["class"]]["scope"], asked(known, target, function)]
    return {"guest": seen("x86_64-qemu-uefi-kvm-optical", "live-console"), "laptop": seen("laptop-1", "audio"),
            "admitted": sorted(name for name, entry in known["targets"].items() if entry["status"] == "admitted")}


@ticket.contrasting("Admit the laptop with the product vision as the reason, and then with no reason.",
                    expected="Both are refused: a direction is not the owner's decision about one machine.",
                    require={"vision": ["invalid-value", "missing-decision"], "none": ["missing-decision"]}, inputs=(TABLE,))
def vision_is_no_decision(work):
    def refused(decision):
        def edit(document):
            row(document, "laptop-1").update(status="admitted", decision=decision)
        return [item["code"] for item in evidence.refusals(lambda: table(work, edit))]
    return {"none": refused(None), "vision": refused("docs/product/vision.md")}
