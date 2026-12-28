"""OSP-ADM-GPU: an accelerator is tested only as one exact runtime, driver and device, below two limits."""
import evidence
from target_fixture import LIMIT, TABLE, asked, functions, intake, table

ticket = evidence.Ticket("OSP-ADM-GPU", "platform-adm-gpu", limits=(LIMIT,))


@ticket.reference("Ask for a computer with an accelerator, with the three exact parts and both limits.",
                  expected="The request may be put to the owner, and the base still needs no accelerator.",
                  require={"answer": "ready to ask the owner", "verdict": "Not run",
                           "asks": ["coolingLimit", "device", "driver", "loadLimit", "runtime"], "neededInTheBase": ["start-without-driver"]},
                  inputs=(TABLE,))
def exact_parts(work):
    known = table(work)
    return {**intake(known, "gpu-host-1"), "asks": sorted(known["classes"]["gpu-research"]["intake"]),
            "neededInTheBase": functions(known, "gpu-research", needed=True)}


@ticket.contrasting("Name only the device, and ask for its speed and whether anybody has one.",
                    expected="The missing parts are named. The table answers neither question, and names no product.",
                    require={"refused": {"runtime": "blocked", "driver": "blocked", "coolingLimit": "blocked", "loadLimit": "blocked"},
                             "speed": "not-covered", "availability": "not-covered", "machine": []}, inputs=(TABLE,))
def device_alone(work):
    known = table(work)
    return {**intake(known, "gpu-host-1", runtime=None, driver=None, coolingLimit=None, loadLimit=None),
            "speed": asked(known, "gpu-host-1", "speed"), "availability": asked(known, "gpu-host-1", "availability"),
            "machine": list(known["targets"]["gpu-host-1"]["machine"])}
