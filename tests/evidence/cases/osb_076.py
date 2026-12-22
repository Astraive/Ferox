"""OSB-076: the unchanged Arch kernel may stand in only under its own conditions."""
import evidence
from ferox_image.kernel import decode_baseline, decode_review
from ferox_image.kernel_patches import decode_series, stock_fallback
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-076", "Stock baseline decision example",
    limits=("The virtual machine results are named, not repeated: the workflow run in the evidence condition holds "
            "their receipts.",
            "The newer package is a changed copy of the input lock. No such package was looked up."))
INPUTS = ("image/inputs.lock.json", *(f"image/kernel/{name}" for name in
                                      ("baseline.json", "config.x86_64", "patch-series.json", "review.json")))


def decide(work, lock: bytes) -> dict:
    return stock_fallback(decode_baseline((work / "baseline.json").read_bytes()), decode(lock),
                          (work / "config.x86_64").read_bytes(),
                          decode_series((work / "patch-series.json").read_bytes()),
                          decode_review((work / "review.json").read_bytes()).evidence)


@ticket.reference("Review the unchanged Arch package with its own configuration.",
                  expected="The fallback has its own evidence and eligibility conditions.",
                  require={"decision": "stock-kernel-eligible",
                           "conditionNames": ["packageInLock", "configuration", "emptySeries", "evidence"]},
                  inputs=INPUTS)
def unchanged_package(work):
    result = decide(work, (work / "inputs.lock.json").read_bytes())
    return result | {"conditionNames": list(result["conditions"])}


@ticket.contrasting("Use a newer package because the reviewed one cannot be downloaded.",
                    expected="Require a new baseline review rather than silent fallback.",
                    require={"codes": ["new-baseline-review-required"]}, inputs=INPUTS)
def newer_package(work):
    def newer(lock):
        row = next(row for row in lock["packages"] if (row["target"], row["name"]) == ("image", "linux"))
        row.update(version="7.3.9.arch1-1", filename="linux-7.3.9.arch1-1-x86_64.pkg.tar.zst",
                   digest="sha256:" + "1" * 64)

    data = evidence.changed(work / "inputs.lock.json", "newer.lock.json", newer)
    refused = evidence.refusals(lambda: decide(work, data))
    return {"codes": [item["code"] for item in refused], "refused": refused}
