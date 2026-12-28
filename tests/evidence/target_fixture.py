"""What the cases about test targets share: the real table, and requests and receipts that are made up."""
import evidence
from ferox_image import admission
from ferox_image.documents import parse_json

TABLE = "docs/project/evidence/targets.json"
LIMIT = ("This checks the table and its rules. No computer, cloud or dock was used, nobody's equipment was approved, and no "
         "function of a device was seen.")


def table(work, edit=None) -> dict:
    """The table as the production code reads it. A changed one is saved, so that its digest is recorded."""
    path = work / "targets.json"
    return admission.decode(evidence.changed(path, "changed-targets.json", edit) if edit else path.read_bytes())


def row(document: dict, identity: str) -> dict:
    return next(item for item in document["targets"] if item["id"] == identity)


def admit(document: dict, identity: str, *machine: str) -> None:
    """Pretend that the owner admitted a machine that doesn't exist. This is done only in a copy."""
    row(document, identity).update(status="admitted", machine=list(machine),
                                   decision="https://github.com/Astraive/Ferox/issues/464#madeup-1")


def receipt(target: str, criterion: str, modality: str, configuration: str, verdict: str = "Pass") -> dict:
    return {"criterionId": criterion, "target": {"id": target, "modality": modality, "configuration": configuration},
            "observation": {"verdict": verdict}, "subject": {"sha256": "0" * 64}, "source": {"revision": "0" * 40}}


def asked(known: dict, target: str, function: str, seen: dict | None = None) -> str:
    """The verdict in one word, or the codes of the refusal."""
    refused = evidence.refusals(lambda: admission.verdict(known, target, function, seen))
    return ", ".join(item["code"] for item in refused) or admission.verdict(known, target, function, seen)["verdict"]


def request(known: dict, target: str, **changes) -> dict:
    """A request with a made-up answer to every question. None leaves an answer out."""
    names = {**known["consent"]["always"], **known["classes"][known["targets"][target]["class"]]["intake"]}
    whole = {"target": target, **{name: f"made-up {name}" for name in names}, **dict.fromkeys(known["consent"]["never"], False)}
    return {name: value for name, value in (whole | changes).items() if value is not None}


def intake(known: dict, target: str, **changes) -> dict:
    """What the check of a request answers: ready or not, and what is missing or forbidden."""
    asked_for = request(known, target, **changes)
    refused = evidence.refusals(lambda: admission.intake(known, asked_for))
    if refused:
        return {"refused": {item["path"].strip("/"): item["code"] for item in refused}}
    return admission.intake(known, asked_for)


def functions(known: dict, name: str, **wanted) -> list[str]:
    return sorted(key for key, value in known["classes"][name]["functions"].items()
                  if all(value[field] == other for field, other in wanted.items()))
