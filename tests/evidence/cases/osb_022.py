"""OSB-022: native versions survive the writer unchanged."""
import evidence
from ferox_image.documents import parse_json
from ferox_image.lock import decode, serialize

ticket = evidence.Ticket(
    "OSB-022", "Round-trip golden fixture",
    limits=("Versions are checked for pacman's form only; they are never compared or ordered.",))
LOCK = "tests/evidence/fixtures/input-lock.json"


def leaf(lock: dict) -> dict:
    return next(package for package in lock["packages"] if (package["target"], package["name"]) == ("image", "leaf"))


@ticket.reference("Round-trip an epoch, a release suffix and a leading zero through the lock writer.",
                  expected="The native spelling survives unchanged.",
                  require={"before": "2:010.04-1.2", "after": "2:010.04-1.2", "sameBytes": True}, inputs=(LOCK,))
def native_spelling(work):
    before = (work / "input-lock.json").read_bytes()
    after = serialize(decode(before))
    (work / "written.json").write_bytes(after)
    return {"before": leaf(parse_json(before))["version"], "after": leaf(parse_json(after))["version"],
            "sameBytes": before == after}


@ticket.contrasting("Use an unquoted number in place of the version string.",
                    expected="Reject coercion with the affected package key.",
                    require={"refused": [{"code": "wrong-type", "path": "/packages/4/version",
                                          "subject": "image:core/leaf", "related": []}]}, inputs=(LOCK,))
def unquoted_number(work):
    data = evidence.changed(work / "input-lock.json", "number.json", lambda lock: leaf(lock).update(version=10.04))
    return {"refused": evidence.refusals(lambda: decode(data))}
