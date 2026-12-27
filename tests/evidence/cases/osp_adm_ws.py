"""OSP-ADM-WS: a workstation needs a shell from the base, and every tool set is a choice."""
import evidence
from target_fixture import LIMIT, TABLE, functions, intake, table

ticket = evidence.Ticket("OSP-ADM-WS", "platform-adm-ws", limits=(LIMIT,))


@ticket.reference("List what a workstation needs, and what comes only with a chosen profile.",
                  expected="The shell for a developer belongs to the base. Compilers, virtual machines and a desktop are choices.",
                  require={"base": ["accessible-console", "developer-shell", "device-start"],
                           "chosen": ["compilers", "desktop-session", "virtual-machines"], "answer": "ready to ask the owner"}, inputs=(TABLE,))
def shell_and_choices(work):
    known = table(work)
    return {"base": functions(known, "workstation", layer="base", needed=True),
            "chosen": functions(known, "workstation", layer="optional-profile", needed=False),
            **intake(known, "workstation-1", workload="shell work, no profile")}


@ticket.contrasting("Change the table so that a workstation needs its compilers and its virtual machines.",
                    expected="The table is refused at both places.",
                    require={"refused": ["compilers", "virtual-machines"], "codes": ["optional-tool-required"]}, inputs=(TABLE,))
def tools_by_default(work):
    names = []

    def edit(document):
        group = next(item for item in document["classes"] if item["id"] == "workstation")
        names.extend(item["id"] for item in group["functions"])
        for item in group["functions"]:
            item["needed"] = item["needed"] or item["id"] in ("compilers", "virtual-machines")
    found = evidence.refusals(lambda: table(work, edit))
    return {"refused": sorted(names[int(item["path"].split("/")[4])] for item in found), "codes": sorted({item["code"] for item in found})}
