#!/usr/bin/env python3
"""Compare the unpacked root of a Ferox live image with the reviewed session, services, packages and files.

    sudo unsquashfs -d root ISO/ferox/x86_64/airootfs.sfs
    sudo python3 -B scripts/check-live-root.py root [--services TABLE.json]

Needs root, because some directories of the image are private. It changes nothing.
"""
from collections import Counter
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import live_session, root_files  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("--services", type=Path, help="write the table of enabled, on-demand and installed units here")
    args = parser.parse_args()
    policy = live_session.decode((ROOT / "image/live-session.json").read_bytes())
    found = root_files.review(ROOT / "image", args.root)
    table = live_session.service_states(policy, live_session.units_of(policy, args.root))
    if args.services:
        args.services.write_text(json.dumps(table, indent=2) + "\n", encoding="utf-8")
    states = Counter(row["state"] for row in table.values())
    print(f"{len(root_files.installed_packages(args.root))} packages, {len(root_files.files(args.root))} files; units: "
          + ", ".join(f"{count} {state}" for state, count in sorted(states.items())))
    for problem in found:
        print(f"ERROR: {problem}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
