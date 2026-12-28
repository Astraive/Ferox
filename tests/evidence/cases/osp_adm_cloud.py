"""OSP-ADM-CLOUD: what a request for a real cloud machine has to say, and that nothing about it is assumed."""
import evidence
from target_fixture import LIMIT, TABLE, asked, functions, intake, receipt, table

ticket = evidence.Ticket("OSP-ADM-CLOUD", "platform-adm-cloud", limits=(LIMIT,))


@ticket.reference("Ask for a cloud machine with every question answered, and leave the end of the access open.",
                  expected="The request may be put to the owner. It is still not approved, and the open date stays open.",
                  require={"answer": "ready to ask the owner", "status": "proposed", "verdict": "Not run", "result": "not-admitted",
                           "asks": ["accessWindow", "account", "isolation", "provider", "removal", "resources"]}, inputs=(TABLE,))
def whole_request(work):
    known = table(work)
    answer = intake(known, "cloud-machine-1", accessWindow="from the owner's yes; the end is open")
    return {**answer, "asks": sorted(known["classes"]["cloud"]["intake"]), "result": asked(known, "cloud-machine-1", "first-start")}


@ticket.contrasting("Leave out the provider, the account and the access, and take the costs for granted. Then offer a local guest instead.",
                    expected="Each gap is named and nothing is filled in. A guest on our own host can't stand in for a cloud.",
                    require={"refused": {"accessWindow": "blocked", "account": "blocked", "provider": "blocked", "assumedCosts": "forbidden"},
                             "localGuest": "not-covered", "seenOnlyInACloud": True}, inputs=(TABLE,))
def nothing_assumed(work):
    known = table(work)
    return {**intake(known, "cloud-machine-1", provider=None, account=None, accessWindow=" ", assumedCosts=True),
            "localGuest": asked(known, "x86_64-qemu-uefi-kvm-optical", "first-start", receipt("x86_64-qemu-uefi-kvm-optical", "CLOUD/first-start", "vm", "made up")),
            "seenOnlyInACloud": functions(known, "cloud", evidence=["cloud"]) == functions(known, "cloud")}
