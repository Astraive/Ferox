"""OSB-077: a kernel change is admitted only with its need, upstream state, owner and end."""
import evidence
from ferox_image.kernel_patches import ADMISSION, approved_queue, assess, decode_series

ticket = evidence.Ticket(
    "OSB-077", "Patch admission rubric",
    limits=("The patches, people and addresses are made up. Ferox has no kernel patch.",
            "The rubric for people is docs/architecture/kernel-patches.md. The program checks that each answer is "
            "there; a reviewer decides whether it is good enough."))
SERIES = "tests/evidence/fixtures/kernel-patches/series.json"


@ticket.reference("Review a patch with a boot requirement and an upstream reference.",
                  expected="Record rationale, maintenance owner and retirement condition.",
                  require={"admitted": True, "recorded": list(ADMISSION)}, inputs=(SERIES,))
def complete_request(work):
    verdict = assess(decode_series((work / "series.json").read_bytes()))[0]
    return {"id": verdict.id, "admitted": verdict.admitted, "recorded": list(verdict.admission),
            "answers": verdict.admission, "questions": ADMISSION}


@ticket.contrasting("Offer a patch without an upstream state or an owner.",
                    expected="Keep it outside the approved queue.",
                    require={"queue": ["example-timeout", "example-early"],
                             "held": {"greeting-text": ["/admission/upstream", "/admission/owner"]}}, inputs=(SERIES,))
def no_owner(work):
    def drop(value):
        del value["patches"][2]["admission"]["upstream"], value["patches"][2]["admission"]["owner"]

    series = decode_series(evidence.changed(work / "series.json", "no-owner.json", drop))
    return {"queue": approved_queue(series),
            "held": {verdict.id: verdict.missing for verdict in assess(series) if not verdict.admitted}}
