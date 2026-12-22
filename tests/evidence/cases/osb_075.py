"""OSB-075: each kernel part has its redistribution entry, and a missing source is flagged."""
import evidence
from ferox_image.kernel import decode_baseline, decode_review, distribution_worksheet

ticket = evidence.Ticket(
    "OSB-075", "Kernel distribution worksheet",
    limits=("The entries are an engineering record, not legal advice. Their conditions are in "
            "docs/architecture/kernel-baseline.md and hold when an image is published; no publication is checked here.",
            "The build does not read the worksheet."))
INPUTS = ("image/kernel/baseline.json", "image/kernel/review.json")


@ticket.reference("Join the kernel, its configuration, sources and license text to their entries.",
                  expected="Every included item has its own recorded disposition.",
                  require={"dispositions": {"kernel-package": "conditional", "upstream-release": "conditional",
                                            "arch-patch": "conditional", "configuration": "conditional",
                                            "recipe": "conditional", "license-text": "conditional"},
                           "obligations": []}, inputs=INPUTS)
def complete_worksheet(work):
    sheet = distribution_worksheet(decode_baseline((work / "baseline.json").read_bytes()),
                                   decode_review((work / "review.json").read_bytes()))
    return {"dispositions": {item["id"]: item["disposition"] for item in sheet["items"]}, **sheet}


def obligations(work, name: str, edit) -> list[dict]:
    """The missing answers after a change of the kernel's own entry, which comes first."""
    data = evidence.changed(work / "review.json", name, lambda value: edit(value["distribution"][0]))
    return distribution_worksheet(decode_baseline((work / "baseline.json").read_bytes()),
                                  decode_review(data))["obligations"]


def missing(*names: str) -> list[dict]:
    return [{"item": "kernel-package", "missing": f"corresponding source {name}", "decision": "human-review"}
            for name in names]


@ticket.contrasting("Leave out the kernel's corresponding source.",
                    expected="Flag the missing obligation for human disposition, once for each part.",
                    require={"obligations": missing("configuration", "recipe", "upstream-release", "arch-patch",
                                                    "license-text")}, inputs=INPUTS)
def missing_source(work):
    return {"obligations": obligations(work, "no-source.json", lambda entry: entry.pop("correspondingSource"))}


@ticket.contrasting("Leave out only the upstream release.",
                    expected="The other parts do not hide it: the one missing part is flagged by name.",
                    require={"obligations": missing("upstream-release")}, inputs=INPUTS)
def one_missing_source(work):
    return {"obligations": obligations(work, "no-upstream.json",
                                       lambda entry: entry["correspondingSource"].remove("upstream-release"))}
