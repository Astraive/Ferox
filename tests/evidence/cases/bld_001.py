"""BLD-001: a lock is a versioned contract with one canonical plan digest."""
import json

import evidence
from ferox_image.documents import parse_json
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "BLD-001", "Versioned build-input lock and its decoder",
    limits=("The fixture is made up; it says nothing about a real candidate.",
            "The committed lock of the real inputs is covered by IMG-001."))
LOCK = "tests/evidence/fixtures/input-lock.json"


@ticket.reference("Decode a miniature lock, then the same lock with every object key in reverse order.",
                  expected="Both have the same canonical plan digest.",
                  require={"refused": [], "sameFile": False, "samePlan": True}, inputs=(LOCK,))
def key_order_does_not_count(work):
    def reverse(value):
        if isinstance(value, dict):
            return {key: reverse(value[key]) for key in reversed(value)}
        return [reverse(item) for item in value] if isinstance(value, list) else value

    original = (work / "input-lock.json").read_bytes()
    reordered = json.dumps(reverse(parse_json(original))).encode()
    (work / "reordered.json").write_bytes(reordered)
    return {"refused": evidence.refusals(lambda: decode(reordered)), "sameFile": original == reordered,
            "samePlan": decode(original).identity == decode(reordered).identity, "plan": decode(original).identity}


@ticket.contrasting("Repeat a package record; remove the architecture; leave a package without a digest.",
                    expected="Each lock is refused before resolution, with one typed diagnostic per rejected field.",
                    require={
                        "duplicate": [{"code": "duplicate-identity", "path": "/packages/7",
                                       "subject": "build:core/keyring", "related": ["/packages/0"]}],
                        "missingArchitecture": [{"code": "missing-field", "path": "/architecture", "subject": None,
                                                 "related": []}],
                        "missingIdentity": [{"code": "missing-identity", "path": "/packages/0/digest",
                                             "subject": "build:core/keyring", "related": []}],
                    }, inputs=(LOCK,))
def malformed_locks_are_refused(work):
    edits = {"duplicate": lambda lock: lock["packages"].append(lock["packages"][0]),
             "missingArchitecture": lambda lock: lock.pop("architecture"),
             "missingIdentity": lambda lock: lock["packages"][0].pop("digest")}
    return {name: evidence.refusals(lambda: decode(evidence.changed(work / "input-lock.json", f"{name}.json", edit)))
            for name, edit in edits.items()}


@ticket.contrasting("Ask for an architecture that Ferox does not build.",
                    expected="The unsupported target has a diagnostic of its own, not that of a damaged lock.",
                    require={"refused": [{"code": "unsupported-architecture", "path": "/architecture",
                                          "subject": "riscv64", "related": []}]}, inputs=(LOCK,))
def unsupported_target_is_separate(work):
    data = evidence.changed(work / "input-lock.json", "other-target.json",
                            lambda lock: lock.update(architecture="riscv64"))
    return {"refused": evidence.refusals(lambda: decode(data))}
