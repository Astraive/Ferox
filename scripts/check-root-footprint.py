#!/usr/bin/env python3
"""Report regular-file payload footprint of a quiescent staged root; do not mount, pack or change it."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))
from ferox_image import footprint, inventory  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--frozen", required=True, type=Path, help="exact gzip inventory from image-root.py review")
    parser.add_argument("--ledger", required=True, type=Path, help="corresponding supplied ownership ledger")
    args = parser.parse_args()
    try:
        report = footprint.measure(args.root, args.frozen.read_bytes(), args.ledger.read_bytes())
        report["procedure"] = {"files": {str(path.relative_to(ROOT)): sha256(path.read_bytes()) for path in (
            Path(__file__).resolve(), Path(footprint.__file__).resolve(), Path(inventory.__file__).resolve())}}
    except (Refusal, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
