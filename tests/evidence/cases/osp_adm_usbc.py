"""OSP-ADM-USBC: each function of a dock is seen on its own, whatever the plug looks like."""
import evidence
from target_fixture import LIMIT, TABLE, admit, asked, functions, intake, receipt, table

ticket = evidence.Ticket("OSP-ADM-USBC", "platform-adm-usbc", limits=(LIMIT,))


FUNCTIONS = ["charging", "display-output", "unplugging", "usb-data", "wired-network"]


@ticket.reference("List the functions of a dock, and how each is seen.",
                  expected="Every function has a criterion, a success and a failure of its own.",
                  require={"functions": FUNCTIONS, "criteria": len(FUNCTIONS), "failures": len(FUNCTIONS), "answer": "ready to ask the owner"},
                  inputs=(TABLE,))
def own_evidence(work):
    known = table(work)
    listed = known["classes"]["dock"]["functions"].values()
    return {**intake(known, "dock-1"), "functions": functions(known, "dock"), "criteria": len({tuple(item["criteria"]) for item in listed}),
            "failures": len({item["failure"] for item in listed})}


@ticket.contrasting("In a copy, admit a made-up dock whose data works, and use that receipt for its display and its charging.",
                    expected="Only data passes. The port and the cable have to be named too.",
                    require={"data": "Pass", "display": "other-function", "charging": "other-function", "displayAlone": "Not run",
                             "plug": "not-covered", "refused": {"hostPort": "blocked", "cable": "blocked"}}, inputs=(TABLE,))
def plug_is_no_promise(work):
    known = table(work, lambda document: admit(document, "dock-1", "Example Dock 1", "firmware 3"))
    seen = receipt("dock-1", "DOCK/usb-data", "physical", "Example Dock 1, firmware 3, USB-C")
    return {"data": asked(known, "dock-1", "usb-data", seen), "display": asked(known, "dock-1", "display-output", seen),
            "charging": asked(known, "dock-1", "charging", seen), "displayAlone": asked(known, "dock-1", "display-output"),
            "plug": asked(known, "dock-1", "every-usb-c-port", seen), **intake(known, "dock-1", hostPort=None, cable=None)}
