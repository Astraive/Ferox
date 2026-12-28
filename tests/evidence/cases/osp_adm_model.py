"""OSP-ADM-MODEL: a receipt counts for the revision that was tested, and not for the name on the box."""
import evidence
from target_fixture import LIMIT, TABLE, admit, asked, receipt, table

ticket = evidence.Ticket("OSP-ADM-MODEL", "platform-adm-model", limits=(LIMIT,))


MACHINE = ("Example Laptop 1", "board revision 1.2", "firmware 7")


@ticket.reference("In a copy, admit one revision of a made-up laptop, and offer a receipt from exactly that one.",
                  expected="The receipt counts for this revision.", require={"verdict": "Pass"}, inputs=(TABLE,))
def tested_revision(work):
    known = table(work, lambda document: admit(document, "laptop-1", *MACHINE))
    return {"verdict": asked(known, "laptop-1", "audio", receipt("laptop-1", "LAPTOP/audio", "physical", ", ".join(MACHINE)))}


@ticket.contrasting("Offer receipts of other revisions with the same name on the box, and one with the name alone.",
                    expected="None of them counts, not even one whose number starts the same.",
                    require={"nextRevision": "other-machine", "longerNumber": "other-machine", "otherFirmware": "other-machine",
                             "nameAlone": "other-machine"}, inputs=(TABLE,))
def same_name(work):
    known = table(work, lambda document: admit(document, "laptop-1", *MACHINE))
    offered = {"nextRevision": "Example Laptop 1, board revision 1.3, firmware 7",
               "longerNumber": "Example Laptop 1, board revision 1.2.1, firmware 7",
               "otherFirmware": "Example Laptop 1, board revision 1.2, firmware 71", "nameAlone": "Example Laptop 1"}
    return {name: asked(known, "laptop-1", "audio", receipt("laptop-1", "LAPTOP/audio", "physical", text)) for name, text in offered.items()}
