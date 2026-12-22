"""OSB-083: each kernel change keeps its origin and its publishing decision."""
import evidence
from ferox_image.kernel_patches import approved_queue, assess, check_review, decode_series

ticket = evidence.Ticket(
    "OSB-083", "Patch provenance ledger",
    limits=("The patches, authors, addresses and decisions are made up. Ferox has no kernel patch.",
            "The program checks that each reference is there. It does not follow it."))
SERIES = "tests/evidence/fixtures/kernel-patches/series.json"


@ticket.reference("Join each patch to the provenance its author supplied.",
                  expected="Keep the source reference and review decision per edit.",
                  require={"eligible": ["example-timeout", "example-early", "greeting-text"],
                           "decisions": {name: f"example-license-review/{name}" for name in
                                         ("example-timeout", "example-early", "greeting-text")}}, inputs=(SERIES,))
def complete_ledger(work):
    series = decode_series((work / "series.json").read_bytes())
    ledger = {verdict.id: verdict.provenance for verdict in assess(series)}
    return {"eligible": approved_queue(series), "ledger": ledger,
            "decisions": {name: row["distribution"] for name, row in ledger.items()}}


@ticket.contrasting("Drop the source reference of one patch.",
                    expected="Exclude that edit from candidate eligibility.",
                    require={"eligible": ["example-timeout", "example-early"],
                             "missing": {"greeting-text": ["/provenance/source"]},
                             "wholeSeries": ["patch-not-admitted"]}, inputs=(SERIES,))
def missing_source(work):
    series = decode_series(evidence.changed(work / "series.json", "no-source.json",
                                            lambda value: value["patches"][2]["provenance"].pop("source")))
    return {"eligible": approved_queue(series),
            "missing": {verdict.id: verdict.missing for verdict in assess(series) if verdict.missing},
            "wholeSeries": [item["code"] for item in evidence.refusals(lambda: check_review(series))]}
