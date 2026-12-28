"""OSP-ADM-SAFE: no test on a real computer without consent, listed actions and a way back."""
import evidence
from target_fixture import LIMIT, TABLE, asked, intake, table

ticket = evidence.Ticket("OSP-ADM-SAFE", "platform-adm-safe", limits=(LIMIT,))


@ticket.reference("Ask for a workstation with every question answered.",
                  expected="The request may be put to the owner. That is not an approval.",
                  require={"answer": "ready to ask the owner", "status": "proposed", "result": "not-admitted"}, inputs=(TABLE,))
def whole_request(work):
    known = table(work)
    return {**intake(known, "workstation-1"), "asks": sorted(known["consent"]["always"]), "result": asked(known, "workstation-1", "device-start")}


@ticket.contrasting("Leave out the owner's approval, the actions, the way back and the word on costs. Then ask for a device that nobody declared.",
                    expected="Each gap blocks the request, and so does the unknown device.",
                    require={"refused": {"approval": "blocked", "disposable": "blocked", "actions": "blocked", "restoration": "blocked",
                                         "assumedCosts": "forbidden"},
                             "unknown": "unknown-target", "result": "not-admitted"}, inputs=(TABLE,))
def without_consent(work):
    known = table(work)
    return {**intake(known, "workstation-1", approval=None, disposable="", actions=None, restoration=None, assumedCosts=None),
            "unknown": asked(known, "somebody-s-laptop", "device-start"), "result": asked(known, "workstation-1", "device-start")}
