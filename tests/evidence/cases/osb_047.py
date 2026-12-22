"""OSB-047: an admitted object is checked again each time before it is used."""
import evidence
from lab import FIXTURE, Lab, reasons, states
from ferox_image.admit import admit, check, publish

ticket = evidence.Ticket(
    "OSB-047", "Cache admission trace",
    limits=("build-iso.sh does not call the check yet. It has to run right before the build reads the directory; "
            "what changes after the check is not seen.",))
APP = "image:core/app"


def alter(file) -> None:
    """Change a file without touching other names of the same inode."""
    data = file.read_bytes()[::-1]
    file.unlink()
    file.write_bytes(data)


@ticket.reference("Admit the store, then use it again unchanged.",
                  expected="Only bytes that were checked again are reused.",
                  require={"first": "admitted", "second": "admitted", "sameProofs": True, "problems": []},
                  inputs=(FIXTURE,))
def unchanged_cache(work):
    with Lab(work) as lab:
        store, output = lab.fill(), lab.stores / "inputs"
        first = lab.admit("first.json")
        publish(admit(lab.lock, store), store, output)
        second = lab.admit("second.json")
        return {"first": first["state"], "second": second["state"], "sameProofs": first["proofs"] == second["proofs"],
                "problems": evidence.refusals(lambda: check(lab.lock, output))}


@ticket.contrasting("Change the cached bytes after the first admission: in the store, and in the input directory.",
                    expected="Neither is reused, and the changed item is named.",
                    require={
                        "store": [{"code": "content-mismatch", "path": "/packages/3", "subject": APP, "related": []}],
                        "directory": [{"code": "invalid-input", "path": "/packages/3", "subject": APP,
                                       "related": []}],
                        "publishedAgain": False, "appState": "failed"}, inputs=(FIXTURE,))
def changed_cache(work):
    with Lab(work) as lab:
        store, output = lab.fill(), lab.stores / "inputs"
        publish(admit(lab.lock, store), store, output)
        alter(output / "packages/app-2.0-1-x86_64.pkg.tar")
        directory = evidence.refusals(lambda: check(lab.lock, output))
        alter(lab.file(APP))
        report = lab.admit("changed-store.json")
        evidence.refusals(lambda: publish(admit(lab.lock, store), store, lab.stores / "again"))
        return {"store": reasons(report, "findings"), "messages": [item["message"] for item in report["findings"]],
                "directory": directory, "appState": states(report)[APP],
                "publishedAgain": (lab.stores / "again").exists()}
