"""OSB-044: the stored bytes are compared with the locked digest."""
import evidence
from lab import FIXTURE, Lab, proof, reasons

ticket = evidence.Ticket(
    "OSB-044", "Byte-verification receipt",
    limits=("SHA-256 is the only algorithm that the lock accepts for packages, indexes and artifacts.",))


def app(lab, report: dict) -> dict:
    result = proof(report, "image:core/app")
    return {"locked": next(package.digest for package in lab.lock.packages if package.key == "image:core/app"),
            "observed": result["object"], "state": result["state"], "size": lab.file("image:core/app").stat().st_size}


@ticket.reference("Read the stored bytes with the declared algorithm.",
                  expected="The observed digest beside the locked one.",
                  require={"locked": "sha256:6f7ab74e669de804ca6e5599e11f4939363ad6e88b64c1d21536f2253dca105c",
                           "observed": "sha256:6f7ab74e669de804ca6e5599e11f4939363ad6e88b64c1d21536f2253dca105c",
                           "state": "verified"}, inputs=(FIXTURE,))
def stored_bytes(work):
    with Lab(work) as lab:
        lab.fill()
        return app(lab, lab.admit("verified.json"))


@ticket.contrasting("Change one byte and keep the length.",
                    expected="A content mismatch, not missing data.",
                    require={"state": "content-mismatch", "size": 10240, "sameDigest": False,
                             "findings": [{"code": "content-mismatch", "path": "/packages/3",
                                           "subject": "image:core/app", "related": []}]}, inputs=(FIXTURE,))
def one_byte(work):
    with Lab(work) as lab:
        lab.fill()
        file = lab.file("image:core/app")
        data = bytearray(file.read_bytes())
        data[600] ^= 1
        file.write_bytes(data)
        report = lab.admit("one-byte.json")
        result = app(lab, report)
        return result | {"sameDigest": result["locked"] == result["observed"], "findings": reasons(report, "findings")}
