"""BRG-003: when a start may count as evidence that no optional part was there."""
import evidence
from ferox_image.documents import parse_json
from ferox_image.integration import native_inventory, witness

SEEN = "tests/evidence/fixtures/integration.json"
ticket = evidence.Ticket(
    "BRG-003", "Bare boot witness comparison", limits=
    ("The observations are made up. Those of the real image are in the receipts BRG-003 and in "
     "tests/boot/observed/bare-boot-witness-comparison.json, and the same code judged them.",))


def judged(work, edit=lambda seen: None) -> dict:
    data = parse_json((work / "integration.json").read_bytes())
    observation, seen = data["witness"], data["witness"]["seen"]
    seen["inventory"] = native_inventory(seen.pop("installed"))
    edit(observation)
    return witness(observation, data["locked"])


def short(result: dict) -> list:
    return [result["verdict"], result["boot"], result["reasons"]]


@ticket.reference("Judge a start with only its own medium, whose packages are those of the lock.",
                  expected="Absent, for this start and this image.",
                  require={"verdict": "absent", "boot": "reached the prompt", "reasons": []}, inputs=(SEEN,))
def bare(work):
    return judged(work)


@ticket.contrasting(
    "Attach a volume of an optional provider that nothing uses, for which systemd has a device unit. In other starts, leave its program, a selected profile, or "
    "a package of another version in the root.", expected="Disqualified, by what was there. The start itself is not called a failure.",
    require={
        "volume": ["disqualified", "reached the prompt", ["another volume is attached: vda, ext4, label SCUD_PAYLOAD"]],
        "unit": ["disqualified", "reached the prompt", ["units of an optional part: scud.socket"]],
        "program": ["disqualified", "reached the prompt", ["programs of an optional part: scud"]],
        "profile": ["disqualified", "reached the prompt", ["a selected profile: /etc/ferox/profile"]],
        "package": ["disqualified", "reached the prompt", ["nano is 9-1 with 0 altered files, the lock has 8-1"]]
    }, inputs=(SEEN,))
def something_there(work):
    def attach(item):
        item["seen"]["volumes"].append({"name": "vda", "type": "ext4", "label": "SCUD_PAYLOAD"})
        item["seen"]["units"].append("dev-disk-by\\x2dlabel-SCUD_PAYLOAD.device")
    return {
        "volume": short(judged(work, attach)), "unit": short(judged(work, lambda item: item["seen"]["units"].append("scud.socket"))),
        "program": short(judged(work, lambda item: item["seen"]["programs"].append("scud"))),
        "profile": short(judged(work, lambda item: item["seen"]["files"].append("/etc/ferox/profile"))),
        "package": short(judged(work, lambda item: item["seen"]["package"].update(version="9-1")))}


@ticket.contrasting("Take the digest of the image or the list of volumes away, and join the observations of two starts.",
                    expected="Not run, or disqualified. A gap never counts as absence.", require={
                        "image": ["Not run", "not judged", ["no exact image"]],
                        "volumes": ["Not run", "not judged", ["volumes was not observed"]],
                        "twoStarts": ["disqualified", "reached the prompt", ["the observations are of two starts"]]}, inputs=(SEEN,))
def withheld(work):
    return {"image": short(judged(work, lambda item: item.pop("image"))),
            "volumes": short(judged(work, lambda item: item["seen"].pop("volumes"))),
            "twoStarts": short(judged(work, lambda item: item["seen"].update(endBootId="00000000-0000-4000-8000-000000000009")))}
