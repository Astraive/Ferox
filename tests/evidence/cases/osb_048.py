"""OSB-048: what the lock declares about a package must be what its archive says."""
import evidence
from lab import FIXTURE, Lab, reasons, states
from ferox_image.admit import admit, publish
from ferox_image.archives import information

ticket = evidence.Ticket(
    "OSB-048", "Catalog-to-archive comparison",
    limits=("Name, version, architecture and base package are compared. The file list is not in Arch's core and extra "
            "indexes, so there is nothing to compare it with.",))
APP = "image:core/app"


@ticket.reference("Compare the declared name, version, target and base with the archive.",
                  expected="A complete match is accepted.",
                  require={"declared": ["app", "2.0-1", "x86_64", "app"], "archive": ["app", "2.0-1", "x86_64", "app"],
                           "findings": [], "state": "admitted"}, inputs=(FIXTURE,))
def exact_match(work):
    with Lab(work) as lab:
        lab.fill()
        report = lab.admit("match.json")
        app = next(package for package in lab.lock.packages if package.key == APP)
        info = information(lab.file(APP), ".PKGINFO")
        return {"declared": [app.name, app.version, app.architecture, app.base],
                "archive": [info[key][0] for key in ("pkgname", "pkgver", "arch", "pkgbase")],
                "findings": reasons(report, "findings"), "state": states(report)[APP]}


@ticket.contrasting("Declare another target and keep the name of the archive.",
                    expected="A mismatch of that field, and no input directory.",
                    require={"findings": [{"code": "archive-mismatch", "path": "/packages/3/architecture",
                                           "subject": APP, "related": []}],
                             "message": "the lock says any, the archive says x86_64", "state": "failed",
                             "filename": "app-2.0-1-x86_64.pkg.tar", "outputWritten": False}, inputs=(FIXTURE,))
def other_target(work):
    with Lab(work) as lab:
        store = lab.fill()
        lock = lab.locked("other-target.lock.json", lambda lock: lock["packages"][3].update(architecture="any"))
        report = lab.admit("other-target.json", lock=lock)
        evidence.refusals(lambda: publish(admit(lock, store), store, lab.stores / "inputs"))
        return {"findings": reasons(report, "findings"), "message": report["findings"][0]["message"],
                "state": states(report)[APP], "filename": lock.packages[3].filename,
                "outputWritten": any(path.name.startswith("inputs") for path in lab.stores.iterdir())}
