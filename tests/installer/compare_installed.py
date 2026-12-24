#!/usr/bin/env python3
"""Compare a finished installation with the image's own list of its files, from outside and without the installer's code.

    sudo python3 -B tests/installer/compare_installed.py --disk DISK.img --contents contents.json.gz

contents.json.gz is written by scripts/build-iso.sh and has the type, content, owner, mode, link and attributes of every path
of the root. The disk is opened read-only, before its first start. What differs has to be exactly what live-only.txt and
installed-differences.txt name: a difference that they do not name is an error, and a line of them that nothing needs is too, but for those in IDLE.
Prints a JSON object. Exit status 0 when nothing is wrong. Needs Linux, root, loop devices and Btrfs.
"""
import argparse
from fnmatch import fnmatchcase
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "image"), str(Path(__file__).resolve().parent)]

from disk_contents import attached, mounted  # noqa: E402
from ferox_image import contents, inventory  # noqa: E402

LISTS = ROOT / "image/profile/airootfs/usr/share/ferox"
# Lines that this installation has no use for, with the reason. Any other line that nothing needs is an error.
IDLE = {**{line: "the test keeps the language and the keyboard that the image has" for line in (
            "changed /etc/locale.conf", "changed /etc/locale.gen", "changed /etc/vconsole.conf", "added /usr/lib/locale/locale-archive")},
        "changed /etc/hostname": "the test keeps the name that the image has",
        "missing /var/lib/ferox/pacman-keyring-ready": "a running live system makes it, and the image does not have it"}
CONTENT = {"digest", "target"}  # all that a "changed" line allows: no other type, mode, owner, group or attribute
WORDS = {"removed": "missing"}  # the installer's word for what inventory.py calls it


def rules():
    def lines(name):
        return [line for line in (LISTS / name).read_text().splitlines() if line and not line.startswith("#")]
    return [f"missing {path}" for path in lines("live-only.txt")] + lines("installed-differences.txt")


def compared(rows):
    """Times are left out: a directory gets a new one with every file that is removed from it."""
    return {path: {key: value for key, value in row.items() if key not in ("time", "sameFileAs")} for path, row in rows.items()}


def installed(disk):
    """Every path of the root as it is on the disk, with /home and /var/log in their places."""
    subprocess.run(["partx", "--update", disk], capture_output=True)
    root = f"{disk}p3"
    with mounted(root, "-o", "ro,subvol=@") as top:
        rows = inventory.take(top)
    for subvolume, place in (("@home", "home"), ("@log", "var/log")):
        with mounted(root, "-o", f"ro,subvol={subvolume}") as top:
            inside = inventory.take(top)
        rows[place] = inside.pop(".")
        rows |= {f"{place}/{path}": row for path, row in inside.items()}
    return rows


def judge(wanted, seen, allowed):
    unused, surprises, number = set(allowed), [], 0
    for item in inventory.differences(compared(wanted), compared(seen)):
        line = f"{WORDS.get(item['change'], item['change'])} /{item['path']}"
        fitting = [rule for rule in allowed if rule.split(" ", 1)[0] == line.split(" ", 1)[0]
                   and item.get("fields", {}).keys() <= CONTENT and fnmatchcase(line.split(" ", 1)[1], rule.split(" ", 1)[1])]
        unused -= set(fitting)
        number += bool(fitting)
        if not fitting:
            surprises.append(f"{line} {json.dumps(item.get('fields', ''))}".strip())
    return {"paths": len(wanted), "expectedDifferences": number, "otherDifferences": surprises, "unusedLines": sorted(unused - IDLE.keys())}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--disk", type=Path, required=True)
    parser.add_argument("--contents", type=Path, required=True)
    args = parser.parse_args()
    with attached(args.disk, "--read-only") as disk:
        result = judge(contents.read(args.contents)["root"]["paths"], installed(disk), rules())
    print(json.dumps(result))
    return 1 if result["otherDifferences"] or result["unusedLines"] else 0


if __name__ == "__main__":
    sys.exit(main())
