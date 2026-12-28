"""OSP-ADM-ENTER: what running Ferox for an organization would need, and that nobody was promised it."""
import evidence
from target_fixture import LIMIT, TABLE, asked, table

ticket = evidence.Ticket("OSP-ADM-ENTER", "platform-adm-enter", limits=(LIMIT,))


@ticket.reference("List what is undecided about running Ferox for others.",
                  expected="Support, the life of a release, recovery and privacy are each named, with what is known today.",
                  require={"undecided": ["lifecycle", "privacy", "recovery", "supportOwner"]}, inputs=(TABLE,))
def open_questions(work):
    model = table(work)["operatingModel"]["undecided"]
    return {"undecided": sorted(model), "today": model}


@ticket.contrasting("Ask an admitted guest for staffing, for a promised uptime and for a certificate.",
                    expected="None of them is authorized, whatever the guest passed.",
                    require={"staffing": "not-authorized", "availability-promise": "not-authorized", "certification": "not-authorized"},
                    inputs=(TABLE,))
def no_promise(work):
    known = table(work)
    return {name: asked(known, "x86_64-qemu-uefi-kvm-optical", name) for name in ("staffing", "availability-promise", "certification")}
