#!/usr/bin/env python3
"""Prove from outside that data which is not part of a restore survived it.

    sudo python3 -B tests/recovery/preserve_check.py record  --disk IMAGE --other IMAGE --out before.json
    sudo python3 -B tests/recovery/preserve_check.py compare --disk IMAGE --other IMAGE --before before.json --out DIRECTORY
                                                             --run RECEIPT [--criterion NAME]

The machine is off, and both images are read read-only: the kept subvolumes of the Ferox disk, and all of the other disk, whose
file system has the same label. Each path is compared by type, content, owner, mode, time, link and attributes. This program
shares no code with the installer, the restore command or their tests, and writes a receipt of its own. RECEIPT is a receipt
of the run that is judged; only its image, machine and commit are taken over.

What returns on purpose is everything in the subvolume @, so it is not looked at. Exit status 0 when nothing differs.
"""
import argparse
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

# Kept by the boundary in docs/architecture/rollback-boundary.md, and what the running system itself writes there.
KEPT = {"home": ("subvol=@home", lambda path: path.endswith("/.bash_history")),
        "log": ("subvol=@log", lambda path: not path.startswith("seed"))}


def run(*arguments):
    return subprocess.run(arguments, check=True, capture_output=True, text=True).stdout.strip()


def describe(path):
    status = path.lstat()
    row = {"type": stat.filemode(status.st_mode)[0], "mode": oct(stat.S_IMODE(status.st_mode)), "owner": status.st_uid,
           "group": status.st_gid, "time": status.st_mtime_ns}
    if stat.S_ISLNK(status.st_mode):
        row["target"] = os.readlink(path)
    elif stat.S_ISREG(status.st_mode):
        row["names"] = status.st_nlink
        with path.open("rb") as file:
            row["sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
    row["attributes"] = {name: os.getxattr(path, name, follow_symlinks=False).hex()
                         for name in sorted(os.listxattr(path, follow_symlinks=False))}
    return row


def tree(device, options, skip):
    """Every path of one mount."""
    rows = {}
    with tempfile.TemporaryDirectory() as folder:
        run("mount", "-t", "btrfs", "-o", f"ro,{options}", device, folder)
        try:
            for place, directories, files in os.walk(folder):
                for name in (*directories, *files):
                    path = Path(place, name)
                    relative = str(path.relative_to(folder))
                    if not skip(relative):
                        rows[relative] = describe(path)
        finally:
            run("umount", folder)
    return rows


def look(disk, other):
    result = {}
    for image, parts in ((disk, KEPT), (other, None)):
        device = run("losetup", "--find", "--show", "--read-only", "--partscan", str(image))
        try:
            subprocess.run(["partx", "--update", device], capture_output=True)
            if parts:
                result |= {name: tree(f"{device}p3", options, skip) for name, (options, skip) in parts.items()}
            else:
                result["other disk"] = tree(device, "subvolid=5", lambda _path: False)
        finally:
            run("losetup", "--detach", device)
    return result


def differences(before, after):
    found = []
    for part in before.keys() | after.keys():
        old, new = before.get(part, {}), after.get(part, {})
        for path in old.keys() | new.keys():
            if path not in new:
                found.append(f"{part}: {path}: lost")
            elif path not in old:
                found.append(f"{part}: {path}: new")
            elif fields := [key for key in old[path].keys() | new[path].keys() if old[path].get(key) != new[path].get(key)]:
                found.append(f"{part}: {path}: another {', '.join(sorted(fields))}")
    return sorted(found)


def receipt(args, before, found, manifests):
    judged = json.loads(args.run.read_text())
    counts = ", ".join(f"{len(rows)} paths in {name}" for name, rows in sorted(before.items()))
    observation = {
        "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": "Fail" if found else "Pass",
        "evidencePointer": judged["observation"]["evidencePointer"],
        "result": f"Compared {counts} with the baseline from before the restore: {len(found)} differences"
                  f"{': ' + '; '.join(found[:10]) if found else ''}. Manifests: {manifests}.",
        "limitations": ["Synthetic data in disk images of a virtual machine. The subvolume @ returns on purpose and is not compared. The "
                        "shell history of the user and the journal are written by every session and are left out."]}
    if found:
        observation["rationale"] = f"{len(found)} paths differ"
    return {"schemaVersion": "1.0", "criterionId": args.criterion, "source": judged["source"], "subject": judged["subject"],
            "target": judged["target"],
            "procedure": {"id": Path(__file__).name, "revision": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()},
            "observation": observation}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("record", "compare"))
    parser.add_argument("--disk", type=Path, required=True)
    parser.add_argument("--other", type=Path, required=True)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--criterion", default="PRESERVE-USER-DATA")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    now = json.dumps(look(args.disk, args.other), sort_keys=True, indent=1)
    if args.action == "record":
        args.out.write_text(now)
        return 0
    before = args.before.read_text()
    found = differences(json.loads(before), json.loads(now))
    digests = ", ".join(f"{name} sha256 {hashlib.sha256(text.encode()).hexdigest()}" for name, text in (("before", before), ("after", now)))
    made = receipt(args, json.loads(before), found, digests)
    path = args.out / f"{args.criterion.lower().replace('/', '-')}-receipt.json"
    path.write_text(json.dumps(made, indent=2) + "\n")
    os.chmod(path, 0o644)
    print("RECEIPT " + json.dumps(made))
    print("\n".join(found[:20]))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
