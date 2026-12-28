"""OSP-ADM-PORT: a removable drive for tests is described exactly, and nobody's own drive is one."""
import evidence
from target_fixture import LIMIT, TABLE, asked, intake, table

ticket = evidence.Ticket("OSP-ADM-PORT", "platform-adm-port", limits=(LIMIT,))


@ticket.reference("Ask for a removable drive with its transport, real size, kept data and the computers it may enter.",
                  expected="The request may be put to the owner.",
                  require={"answer": "ready to ask the owner", "verdict": "Not run", "asks": ["access", "capacity", "persistence", "transport"]},
                  inputs=(TABLE,))
def drive_for_tests(work):
    known = table(work)
    return {**intake(known, "portable-drive-1"), "asks": sorted(known["classes"]["portable"]["intake"])}


@ticket.contrasting("Ask with somebody's own drive and computer, and leave open whether kept data is encrypted.",
                    expected="Both are forbidden, the open question is named, and a computer in use can't be asked for at all.",
                    require={"refused": {"persistence": "blocked", "personalDevice": "forbidden", "everydayDisk": "forbidden"},
                             "inUse": {"refused": {"target": "excluded"}}, "anyComputer": "not-covered"}, inputs=(TABLE,))
def personal_drive(work):
    known = table(work)
    return {**intake(known, "portable-drive-1", persistence=None, personalDevice=True, everydayDisk=True),
            "inUse": intake(known, "computer-in-use"), "anyComputer": asked(known, "portable-drive-1", "any-computer")}
