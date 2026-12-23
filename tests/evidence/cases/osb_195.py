"""OSB-195: who owns a file, down to the digest of the locked package."""
from dataclasses import replace

import evidence
from ferox_image.lock import Package, decode
from ferox_image.native_root import contributions, locked_owner, lookups
from root_fixture import INPUTS, LIMIT, Lab, found

LOCK = "image/inputs.lock.json"
ticket = evidence.Ticket(
    "OSB-195", "Native ownership lookup receipt",
    limits=(LIMIT,
            "The lock rows of the made-up packages have made-up digests, and no made-up package has systemd. In a build, "
            "image-root.py review does the same lookups with the real lock and the records of the root, stops when one has no "
            "answer, and keeps them in contents.json.gz.", "In a build, the records in the root have to be the "
            "lists of files inside the admitted packages, byte for byte, and pacman reads the same records in the live system."))
CORE = ("/etc/passwd", "/usr/bin/bash", "/usr/lib/libc.so.6", "/usr/lib/libdisk.so.1")


def lock_of(work, lab):
    rows = tuple(
        Package("image", "core", name, package["version"], "x86_64", name, f"{name}.pkg.tar.zst", 1, f"sha256:{number:064x}", (
            "MIT",), tuple(package["requires"]), "unreviewed") for number, (name, package) in enumerate(lab.packages.items(), 1))
    return replace(decode((work / "inputs.lock.json").read_bytes()), packages=rows)


@ticket.reference(
    "Look up the owners of four core files. Then ask for all core files and a command, as a build does for its ledger.", expected="Lookups identify the exact admitted native package.", require={
        "owners": {
            "/etc/passwd": f"image:core/filesystem 1-1 sha256:{1:064x}", "/usr/bin/bash": f"image:core/bash 5-1 sha256:{3:064x}",
            "/usr/lib/libc.so.6": f"image:core/glibc 2-1 sha256:{2:064x}",
            "/usr/lib/libdisk.so.1": f"image:core/diskio 4-1 sha256:{5:064x}"
        }, "ledger": {
            "/etc/passwd": f"image:core/filesystem 1-1 sha256:{1:064x}", "/usr/bin/bash": f"image:core/bash 5-1 sha256:{3:064x}",
            "/usr/bin/resize-disk": f"image:core/disktools 3-1 sha256:{4:064x}",
            "/usr/lib/ld-linux-x86-64.so.2": f"image:core/glibc 2-1 sha256:{2:064x}",
            "/usr/lib/libc.so.6": f"image:core/glibc 2-1 sha256:{2:064x}"
        }, "without": [["orphan", "/usr/lib/systemd/systemd"]]
    }, inputs=(*INPUTS, LOCK))
def core_files(work):
    lab = Lab(work)
    lock, contributed = lock_of(work, lab), lab.contributed
    rows, without = lookups(contributed, lock, ["/usr/bin/resize-disk"])
    return {"owners": {path: locked_owner(contributed, lock, path) for path in CORE}, "ledger": rows,
            "without": [[item.code, item.path] for item in without]}


@ticket.contrasting(
    "Remove the record of one package and keep its files.",
    expected="Report the orphan rather than assigning it to the nearest package.", require={
        "refused": [{"code": "orphan", "path": "/usr/lib/libdisk.so.1", "subject": "/usr/lib/libdisk.so.1", "related": []}],
        "ledger": [{"code": "unknown-path", "at": "/usr/lib/libdisk.so.1", "related": []}]
    }, inputs=(*INPUTS, LOCK))
def missing_record(work):
    lab = Lab(work)
    lock = lock_of(work, lab)
    contributed = contributions({name: lab.record(name) for name in lab.packages if name != "diskio"})
    from ferox_image import root_ledger
    return {"refused": evidence.refusals(lambda: locked_owner(contributed, lock, "/usr/lib/libdisk.so.1")),
            "ledger": found(root_ledger.account(lab.rows, contributed, lab.profile, lab.reviewed)[1])}
