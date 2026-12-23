"""OSB-220: the identity of a medium is made of what goes into it, never of the finished file."""
import evidence
from ferox_image.documents import sha256
from ferox_image.lock import decode
from ferox_image.medium import derive

LOCK = "image/inputs.lock.json"
ticket = evidence.Ticket(
    "OSB-220", "Media identity derivation",
    limits=("The lock is the image's own; the other parts of the record stand for the recipe, the profile, the tools and the builder. A build takes "
            "them from its job, which any change of them would make another one.",
            "The identity has 8,640,000 values for each snapshot. Two builds of other inputs can have the same one, rarely; one start then finds "
            "two media only when both are attached."))
EPOCH = 1_797_292_800  # 2026-12-15


def record(work) -> dict[str, str]:
    return {"lock": decode((work / "inputs.lock.json").read_bytes()).identity,
            **{name: sha256(name.encode()) for name in ("recipe", "toolchain", "profile", "builder")}}


@ticket.reference("Derive the identity twice from one record, and once from a record with another profile.",
                  expected="Derivation is repeatable without hashing the unfinished ISO.",
                  require={"same": True, "otherProfile": True, "day": "2026-12-15", "digits": 16,
                           "record": ["builder", "lock", "profile", "recipe", "toolchain"]}, inputs=(LOCK,))
def repeatable(work):
    parts = record(work)
    first, second = derive(parts, EPOCH), derive(dict(reversed(parts.items())), EPOCH)
    other = derive(parts | {"profile": sha256(b"another profile")}, EPOCH)
    return {"same": first == second, "otherProfile": other["identity"] != first["identity"], "day": first["identity"][:10],
            "digits": len(first["identity"].replace("-", "")), "record": list(first["record"]), "identity": first["identity"]}


@ticket.contrasting("Put the digest of the finished ISO, and that of the index of its files, into the record.",
                    expected="Detect the circular dependency and keep the final hash external.",
                    require={"refused": [{"code": "circular-identity", "path": "/record/index", "subject": "index", "related": []},
                                         {"code": "circular-identity", "path": "/record/iso", "subject": "iso", "related": []}]}, inputs=(LOCK,))
def own_digest(work):
    parts = record(work) | {"iso": sha256(b"the finished file"), "index": sha256(b"its files")}
    return {"refused": evidence.refusals(lambda: derive(parts, EPOCH))}
