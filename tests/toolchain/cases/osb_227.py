"""OSB-227: what a medium says about its making does not depend on who makes it, and a text that varies is named."""
import evidence
from ferox_image import contents
from small_medium import FIXTURE, planned_medium

ticket = evidence.Ticket(
    "OSB-227", "ISO descriptor comparison", limits=
    ("Two runs in one build root, as two users by name with other homes, time zones, host names and clocks of their files. Two whole builds on "
     "two computers are compared by the image workflow.",))


def written(work, name: str, **maker) -> dict:
    place = work / name
    place.mkdir()
    for path in work.iterdir():
        if path.name == "small-medium":
            (place / path.name).symlink_to(path)

    def read(iso, plan, tree, image):
        return {"volume": contents.volume(iso), "digest": contents.file_digest(iso)}
    result = planned_medium(place, read, **maker)
    (place / "small-medium").unlink()
    return result


@ticket.reference("Write the same files twice, for two made-up builders.",
                  expected="Declared descriptors and generated timestamps remain stable.",
                  require={"same": [], "sameBytes": True, "identity": "2026010210203040",
                           "preparer": "PREPARED BY FEROX"}, inputs=(FIXTURE,))
def two_builders(work):
    first = written(work, "one", builder={"USER": "alice", "HOME": "/home/alice", "TZ": "Asia/Tokyo", "HOSTNAME": "alpha"})
    second = written(work, "two", builder={"USER": "bob", "HOME": "/home/bob", "TZ": "America/Lima", "HOSTNAME": "beta"},
                     later=86_400)
    return {"same": contents.plain(first["volume"], second["volume"]), "sameBytes": first["digest"] == second["digest"],
            "identity": first["volume"]["modified"], "preparer": first["volume"]["preparer"], "volume": first["volume"]}


@ticket.contrasting(
    "Let the producer's text hold the name of the builder.",
    expected="Attribute the changed descriptor rather than ignoring byte drift.",
    require={"changed": [{"path": "preparer", "values": ["PREPARED BY ALICE", "PREPARED BY BOB"]}],
             "sameBytes": False}, inputs=(FIXTURE,))
def varying_producer(work):
    first, second = (written(work, name, preparer=f"prepared by {name}") for name in ("alice", "bob"))
    return {"changed": contents.plain(first["volume"], second["volume"]), "sameBytes": first["digest"] == second["digest"]}
