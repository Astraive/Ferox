"""OSB-046: nothing to check with is not the same as a failed check."""
import evidence
from lab import FIXTURE, Lab, proof, with_signature

ticket = evidence.Ticket(
    "OSB-046", "Verification state table",
    limits=("Arch signs packages and the bootstrap system, not its indexes. An index is verified by its pinned digest "
            "alone.",))
KEYS = {"index": "index:core", "artifact": "artifact:bootstrap", "package": "image:core/app"}


def row(report: dict, key: str) -> dict:
    result = proof(report, key)
    return {"source": result["source"], "state": result["state"], "code": result["code"]}


@ticket.reference("Verify one source of each class with complete material.",
                  expected="Each is verified, with its source class.",
                  require={name: {"source": name, "state": "verified", "code": None} for name in KEYS},
                  inputs=(FIXTURE,))
def complete_material(work):
    with Lab(work) as lab:
        lab.fill()
        report = lab.admit("complete.json")
    return {name: row(report, key) for name, key in KEYS.items()}


@ticket.contrasting("Leave out a signature that a source needs, or the keyring. Beside them, a bad signature and a "
                    "missing artifact.",
                    expected="Unverified: neither verified, nor failed, nor missing.",
                    require={
                        "packageWithoutSignature": {"source": "package", "state": "unverified",
                                                    "code": "missing-verification-material"},
                        "artifactWithoutSignature": {"source": "artifact", "state": "unverified",
                                                     "code": "missing-verification-material"},
                        "noKeyring": {"source": "package", "state": "unverified",
                                      "code": "missing-verification-material"},
                        "badSignature": {"source": "artifact", "state": "rejected", "code": "unknown-key"},
                        "missingArtifact": {"source": "package", "state": "missing", "code": "missing-object"}},
                    inputs=(FIXTURE,))
def missing_material(work):
    app, bootstrap = KEYS["package"], KEYS["artifact"]
    result = {}
    with Lab(work) as lab:
        lock, store = with_signature(lab, "no-signature", "app", None)
        result["packageWithoutSignature"] = row(lab.admit("package-without-signature.json", store, lock), app)
        for name, key, removed, replacement in (
                ("artifactWithoutSignature", bootstrap, "signature:bootstrap", None),
                ("noKeyring", app, "build:core/archlinux-keyring", None),
                ("badSignature", bootstrap, "signature:bootstrap", "stranger/bootstrap.tar.sig"),
                ("missingArtifact", app, app, None)):
            lab.fill(name)
            file = lab.file(removed, name)
            file.unlink()
            if replacement:
                file.write_bytes((lab.root / replacement).read_bytes())
            result[name] = row(lab.admit(f"{name}.json", name), key)
    return result
