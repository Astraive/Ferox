#!/usr/bin/env python3
"""List what the image would pass on, and which review evidence there is.

Reads an admitted input directory. This is evidence for a review: it approves nothing.
See docs/architecture/redistribution-ledger.md.
"""
from pathlib import Path
import argparse
import json
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.admit import check  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.ledger import decode_reviews, make_ledger, root_inventory  # noqa: E402
from ferox_image.lock import decode  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lock", type=Path, default=ROOT / "image/inputs.lock.json")
    parser.add_argument("--inputs", type=Path, required=True, help="made by scripts/admit-image-inputs.py")
    parser.add_argument("--reviews", type=Path, help="review records; without them everything is pending")
    parser.add_argument("--root", type=Path, help="a finished image root; find the component of each file in it")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-eligible", action="store_true", help="fail while anything is not eligible")
    args = parser.parse_args()
    try:
        lock = decode(args.lock.read_bytes())
        check(lock, args.inputs)
        reviews = decode_reviews(args.reviews.read_bytes()) if args.reviews else {}
        ledger = make_ledger(lock, lambda package: args.inputs / "packages" / package.filename, reviews,
                             root_inventory(args.root) if args.root else None)
        args.output.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (Refusal, OSError, tarfile.TarError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    verdicts = ledger["image"]["verdicts"]
    print(", ".join(f"{count} {verdict}" for verdict, count in verdicts.items()) + " in the image")
    if ledger["root"]:
        new = len(ledger["root"]["new"])
        print(f"{ledger['root']['files']} files in the root, {new} of them not as the image's packages have them")
    return 1 if args.require_eligible and ledger["image"]["openItems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
