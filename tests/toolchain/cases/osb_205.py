"""OSB-205: generated files belong to the guest's own numbers, whoever builds."""
import evidence
from ferox_image import inventory, staging
from small_medium import EPOCH, FIXTURE, SESSION, checkout, owners

ticket = evidence.Ticket(
    "OSB-205", "Ownership normalization pair",
    limits=("The numbers are those of image/live-session.json, which every build compares with the image's account files.",))


@ticket.reference("Place one profile from the checkouts of two builders with other user and group numbers.",
                  expected="Both map to the declared numeric guest owner.",
                  require={"before": [["1000:1001"], ["2500:2501"]], "root": [["0:0"], ["0:0"]], "live": [["1000:1000"], ["1000:1000"]]},
                  inputs=(FIXTURE, SESSION))
def two_builders(work):
    seen = {"before": [], "root": [], "live": []}
    for number, builder in enumerate((1000, 2500)):
        source = checkout(work, f"checkout-{number}", owner=builder)
        seen["before"].append(owned(source))
        for name in ("root", "live"):
            staging.place(source, work / f"{name}-{number}", owners(work).numbers(f"{name}:{name}"), EPOCH)
            seen[name].append(owned(work / f"{name}-{number}"))
    return seen


def owned(tree) -> list[str]:
    return sorted({f"{row['owner']}:{row['group']}" for row in inventory.take(tree).values()})


@ticket.contrasting("Ask for a group that the guest does not have, but the builder's computer does.",
                    expected="Reject the mapping without copying an arbitrary host group.",
                    require={"refused": [{"code": "unknown-group", "path": "/identities", "subject": "wheel", "related": []}],
                             "onThisComputer": True, "copied": False}, inputs=(FIXTURE, SESSION))
def unknown_group(work):
    refused = evidence.refusals(lambda: staging.place(work / "small-medium/profile", work / "placed",
                                                      owners(work).numbers("root:wheel"), EPOCH))
    with open("/etc/group", encoding="utf-8") as stream:
        known = any(line.startswith("wheel:") for line in stream)
    return {"refused": refused, "onThisComputer": known, "copied": (work / "placed").exists()}
