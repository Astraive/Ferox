#!/usr/bin/env python3
"""Compare the unpacked root of a Ferox live image with the reviewed session, services, packages and files.

    sudo unsquashfs -d root ISO/ferox/x86_64/airootfs.sfs
    sudo python3 -B scripts/check-live-root.py root [--iso ISO --out DIR]

Needs root, because some directories of the image are private. It changes nothing in the root. DIR receives
services.json, a table of enabled, on-demand and installed units for each service manager, and receipt.json, tied to the ISO.
"""
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
import argparse
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/boot")]

from boot_test import repository_state  # noqa: E402
from ferox_image import live_session, root_files  # noqa: E402
from guest_cases import evidence_pointer  # noqa: E402
from serial_vm import sha256  # noqa: E402

PROCEDURE = ("scripts/check-live-root.py", "image/ferox_image/live_session.py", "image/ferox_image/root_files.py",
             "image/ferox_image/live_state.py", "image/ferox_image/live_terminal.py", "image/ferox_image/units.py",
             "image/live-session.json", "image/live-state.json", "image/live-terminal.json", "image/root-files.json")


def procedure_revision() -> str:
    return hashlib.sha256(b"".join((ROOT / name).read_bytes() for name in PROCEDURE)).hexdigest()


def receipt(iso: Path, summary: str, problems: list[str]) -> dict:
    revision, dirty = repository_state()
    limits = ["The files were read, and nothing was started. The receipts of the virtual machine tests cover the start."]
    if dirty:
        limits.append("The checkout had local changes on top of the source revision.")
    observation = {
        "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": "Fail" if problems else "Pass",
        "evidencePointer": evidence_pointer(),
        "result": f"{summary}. Differences from the reviewed accounts, home, services, writable places, shell, commands, consoles, packages and files: {len(problems)}.",
        "limitations": limits}
    if problems:
        observation["rationale"] = "; ".join(problems[:20])
    return {
        "schemaVersion": "1.0", "criterionId": "IMG-003/reviewed-root", "source": {"revision": revision},
        "subject": {"kind": "image", "identity": iso.name, "sha256": sha256(iso)},
        "target": {"id": "live-root-files", "modality": "synthetic",
                   "configuration": "The image's root file system, unpacked and read on the build machine"},
        "procedure": {"id": PROCEDURE[0], "revision": procedure_revision()}, "observation": observation}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("--iso", type=Path)
    parser.add_argument("--out", type=Path, metavar="DIR")
    args = parser.parse_args()
    if bool(args.iso) != bool(args.out):
        parser.error("--iso and --out belong together")
    policy = live_session.decode((ROOT / "image/live-session.json").read_bytes())
    problems = list(map(str, root_files.review(ROOT / "image", args.root)))
    table = {"system": live_session.service_states(policy.system, live_session.units_of(policy, args.root)),
             "user": live_session.service_states(policy.user, live_session.user_units_of(policy, args.root))}
    summary = f"{len(root_files.installed_packages(args.root))} packages, {len(root_files.files(args.root))} files"
    for manager, rows in table.items():
        states = Counter(row["state"] for row in rows.values())
        summary += f"; {manager} units: " + ", ".join(f"{count} {state}" for state, count in sorted(states.items()))
    print(summary)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, value in (("services.json", table), ("receipt.json", receipt(args.iso, summary, problems))):
            (args.out / name).write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
            print(f"{name.removesuffix('.json').upper()} {json.dumps(value)}")  # for the job's log
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
