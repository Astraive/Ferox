"""OSB-078: a patch series is read in order, with exact digests."""
import evidence
from ferox_image.kernel_patches import decode_series, serialize_series

ticket = evidence.Ticket(
    "OSB-078", "Series schema fixture",
    limits=("The patches are made up. Nothing is applied in this case.",))
SERIES = "tests/evidence/fixtures/kernel-patches/series.json"


@ticket.reference("Read an ordered series and write it again.",
                  expected="Sequence, prerequisites and base identity survive.",
                  require={"sameBytes": True, "sequence": ["example-timeout", "example-early", "greeting-text"],
                           "prerequisites": {"example-timeout": [], "example-early": ["example-timeout"],
                                             "greeting-text": []}}, inputs=(SERIES,))
def round_trip(work):
    before = (work / "series.json").read_bytes()
    after = serialize_series(decode_series(before))
    (work / "written.json").write_bytes(after)
    series = decode_series(after)
    return {"sameBytes": before == after, "sequence": [patch.id for patch in series.patches],
            "prerequisites": {patch.id: patch.requires for patch in series.patches},
            "base": [series.label, series.tree], "digests": [patch.digest for patch in series.patches],
            "identity": series.identity}


@ticket.contrasting("Give two entries the same id.",
                    expected="Report both positions before any application.",
                    require={"refused": [{"code": "duplicate-identity", "path": "/patches/2",
                                          "subject": "example-timeout", "related": ["/patches/0"]}]}, inputs=(SERIES,))
def repeated_id(work):
    data = evidence.changed(work / "series.json", "repeated.json",
                            lambda value: value["patches"][2].update(id="example-timeout"))
    return {"refused": evidence.refusals(lambda: decode_series(data))}
