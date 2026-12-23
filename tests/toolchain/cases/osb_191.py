"""OSB-191: pacman fills an empty root with verified packages, and with an unverified one it writes none of them."""
from pathlib import Path
import re
import shutil
import subprocess
import sys

import evidence
from ferox_image import inventory, lock, native_root, root_ledger

LOCK, CONFIGURATION = "image/inputs.lock.json", "image/profile/pacman.conf"
CACHE, INDEXES = Path("/var/cache/pacman/pkg"), Path("/var/lib/pacman/sync")
WANTED = ("glibc",)
MADE = {"pacman": (".", "etc/pacman.d", "var/lib/pacman*", "var/log/pacman.log", "var/cache/pacman*"),
        "ldconfig, which pacman calls": ("etc/ld.so.cache", "var/cache/ldconfig*"),
        "a hook of glibc": ("usr/lib/gconv/gconv-modules.cache",)}
OWN = {"generated": {name: {"by": producer, "why": "beside the packages"} for producer, names in MADE.items() for name in names},
       "replaced": {}}
ticket = evidence.Ticket(
    "OSB-191", "Root extraction ledger", limits=
    ("Five locked packages with their real signatures, without install scripts. The build of an image installs all of them in the "
     "same way, from the same admitted files, and makes the same comparison with all of its paths.",
     "Admission refuses such a file before that; its own records show it."))


def approved(work) -> dict[str, lock.Package]:
    packages = {
        package.name: package for package in lock.decode((work / "inputs.lock.json").read_bytes()).packages
        if package.target == "image"
    }
    names = list(WANTED)
    for name in names:
        names += [need for need in packages[name].requires if need not in names]
    return {name: packages[name] for name in names}


def pacman(work, root: Path, offered: Path, *arguments) -> subprocess.CompletedProcess:
    """As pacstrap calls it: another root with a database of its own, and signatures required. `offered` stands for the mirror."""
    (root / "var/lib/pacman/sync").mkdir(parents=True)
    for index in INDEXES.glob("*.db"):
        shutil.copyfile(index, root / "var/lib/pacman/sync" / index.name)
    text = (work / "pacman.conf").read_text(encoding="utf-8")
    (work / "used.conf").write_text(re.sub(r"^Server = .*$", f"Server = file://{offered}", text, flags=re.MULTILINE),
                                    encoding="utf-8")
    (work / "hooks").mkdir(exist_ok=True)
    return subprocess.run([
        "pacman", "--root", root, "--dbpath", root / "var/lib/pacman", "--cachedir", root / "var/cache/pacman/pkg", "--config",
        work / "used.conf", "--gpgdir", "/etc/pacman.d/gnupg", "--hookdir", work / "hooks", "--logfile",
        root / "var/log/pacman.log", "--noscriptlet", "--noconfirm", *arguments
    ], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)


def staged(work, change=lambda cache: None, files: bool = False) -> dict:
    root, cache, packages = work / "root", work / "mirror", approved(work)
    for path in (root / "var/log", root / "var/cache/pacman/pkg", cache):
        path.mkdir(parents=True)
    for package in packages.values():
        for ending in ("",) if files else ("", ".sig"):
            shutil.copyfile(CACHE / f"{package.filename}{ending}", cache / f"{package.filename}{ending}")
    change(cache)
    done = pacman(work, root, cache,
                  *(("-U", *(cache / package.filename for package in packages.values())) if files else ("-S", *WANTED)))
    if not files and done.returncode:
        print(done.stdout[-1500:], done.stderr[-1500:], file=sys.stderr)
    plan = native_root.plan(packages.values(), WANTED)
    contributed = native_root.contributions(
        {name: native_root.record(CACHE / package.filename) for name, package in packages.items()})
    rows = inventory.take(root)
    ledger, problems = root_ledger.account(rows, contributed, (), OWN)
    present = [path for path in contributed if path in rows and rows[path]["type"] != "directory"]
    result = {
        "installed": done.returncode == 0, "steps": [step["package"] for step in plan["steps"]], "order": [
            str(item)
            for item in native_root.check_order(plan["steps"], {name: package.requires for name, package in packages.items()},
                                                native_root.installed_order(done.stdout))
        ], "declaredPaths": len(contributed), "presentFiles": len(present),
        "missing": sum(path not in rows for path in contributed), "differences": [
            str(item)
            for item in inventory.package_deltas({path: next(iter(by.values())) for path, by in contributed.items()}, rows)
        ][:10], "withoutOwner": [str(item) for item in problems], "libc": ledger.get("usr/lib/libc.so.6", {}).get("names"),
        "says": sorted(reason for reason in ("missing required signature", "invalid or corrupted package")
                       if reason in done.stdout + done.stderr)
    }
    for path in (root, cache, work / "hooks"):
        shutil.rmtree(path)
    (work / "used.conf").unlink()  # it has the address of the directory
    return result


@ticket.reference(
    "Install glibc and the four packages it needs into an empty root, from the admitted files.",
    expected="All declared files appear with their recorded owners.", require={
        "installed": True, "order": [], "missing": 0, "differences": [], "withoutOwner": [], "libc": ["glibc"], "steps": [
            "image:core/iana-etc", "image:core/filesystem", "image:core/linux-api-headers", "image:core/tzdata",
            "image:core/glibc"
        ]
    }, inputs=(LOCK, CONFIGURATION))
def verified_set(work):
    return staged(work)


@ticket.contrasting("Change one byte in the middle of one of the five files.",
                    expected="Stop staging without exposing a complete root.",
                    require={"installed": False, "presentFiles": 0,
                             "says": ["invalid or corrupted package"]}, inputs=(LOCK, CONFIGURATION))
def changed_archive(work):
    def change(cache):
        file = cache / approved(work)["tzdata"].filename
        data = bytearray(file.read_bytes())
        data[len(data) // 2] ^= 1
        file.write_bytes(data)
    return staged(work, change)


@ticket.contrasting("Offer the same good files without their signatures.",
                    expected="Stop staging without exposing a complete root.",
                    require={"installed": False, "presentFiles": 0,
                             "says": ["missing required signature"]}, inputs=(LOCK, CONFIGURATION))
def unsigned_archives(work):
    return staged(work, files=True)
