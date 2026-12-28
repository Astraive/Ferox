"""OSP-ADM-HEAD: a computer without a display has its own row, and passes nothing about a desktop."""
import evidence
from target_fixture import LIMIT, TABLE, admit, asked, functions, intake, receipt, table

ticket = evidence.Ticket("OSP-ADM-HEAD", "platform-adm-head", limits=(LIMIT,))


@ticket.reference("Ask for a computer without a display, with its console, network, volumes and operator.",
                  expected="The request may be put to the owner, and it asks other things than a workstation or a portable drive.",
                  require={"answer": "ready to ask the owner", "asks": ["console", "networkObservation", "operator", "volumes"],
                           "sharedWithWorkstation": [], "sharedWithPortable": []}, inputs=(TABLE,))
def own_row(work):
    known = table(work)
    own = known["classes"]["headless"]["intake"]
    return {**intake(known, "headless-1"), "asks": sorted(own),
            "sharedWithWorkstation": sorted(own.keys() & known["classes"]["workstation"]["intake"].keys()),
            "sharedWithPortable": sorted(own.keys() & known["classes"]["portable"]["intake"].keys())}


@ticket.contrasting("In a copy, admit a made-up computer and let its console start pass. Then ask about its desktop.",
                    expected="The console start passes, and the desktop is not covered by it.",
                    require={"console": "Pass", "desktop": "not-covered", "needed": ["console-start", "network-return", "volume-return"]},
                    inputs=(TABLE,))
def no_desktop_from_a_console(work):
    known = table(work, lambda document: admit(document, "headless-1", "Example Board 1", "revision A"))
    seen = receipt("headless-1", "HEADLESS/console-start", "physical", "Example Board 1, revision A, serial console")
    return {"console": asked(known, "headless-1", "console-start", seen), "desktop": asked(known, "headless-1", "desktop-display", seen),
            "needed": functions(known, "headless", needed=True)}
