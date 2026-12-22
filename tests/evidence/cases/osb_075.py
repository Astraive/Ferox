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


@ticket.contrasting("Leave out the kernel's corresponding source.",
                    expected="Flag the missing obligation for human disposition.",
                    require={"obligations": [{"item": "kernel-package", "missing": "corresponding source",
                                              "decision": "human-review"}]}, inputs=INPUTS)
def missing_source(work):
    data = evidence.changed(work / "review.json", "no-source.json",
                            lambda value: value["distribution"][0].pop("correspondingSource"))
    return {"obligations": distribution_worksheet(decode_baseline((work / "baseline.json").read_bytes()),
                                                  decode_review(data))["obligations"]}
