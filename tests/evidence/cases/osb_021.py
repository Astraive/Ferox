"""OSB-021: the envelope is decoded before any package entry."""
import evidence
from ferox_image.lock import DECODERS, decode

ticket = evidence.Ticket(
    "OSB-021", "Decoder decision trace",
    limits=("Only schema version 1 exists; the unknown version is made up.",
            "The whole file is parsed as JSON first. No package entry is interpreted before the envelope is accepted."))
LOCK = "tests/evidence/fixtures/input-lock.json"


def trace(data: bytes) -> dict:
    """Decode with the production decoders, each wrapped to note that it was called."""
    calls = []

    def noted(version, decoder):
        def call(value):
            calls.append(version)
            return decoder(value)
        return call

    decoders = {version: noted(version, decoder) for version, decoder in DECODERS.items()}
    packages = []
    refused = evidence.refusals(lambda: packages.extend(decode(data, decoders).packages))
    return {"decodersCalled": calls, "refused": refused, "packages": [package.key for package in packages]}


@ticket.reference("Read a supported version with a valid entry list.",
                  expected="Route to the declared decoder exactly once.",
                  require={"decodersCalled": [1], "refused": []}, inputs=(LOCK,))
def supported_version(work):
    return trace((work / "input-lock.json").read_bytes())


@ticket.contrasting("Supply an unknown major revision, with package entries that no decoder could read.",
                    expected="Return the version path and no interpreted packages.",
                    require={"decodersCalled": [], "packages": [],
                             "refused": [{"code": "unsupported-schema-version", "path": "/schemaVersion",
                                          "subject": None, "related": []}]}, inputs=(LOCK,))
def unknown_version(work):
    return trace(evidence.changed(work / "input-lock.json", "version-2.json",
                                  lambda lock: lock.update(schemaVersion=2, packages=["unreadable"])))
