#!/usr/bin/env python3
"""Sort the test receipts of one built image: which may be reviewed as evidence about it, and why the others may not.

    check-evidence.py IMAGE RECEIPT...    IMAGE: the directory with the result of scripts/build-iso.sh

The result has to agree with its build receipt, and that with the input lock and with one commit. A receipt has to name the image's digest, the commit it was built from, a complete target, and a test procedure as it
is in this checkout, and to have been seen with registered firmware. Exit status 1 when one does not. Eligible is not accepted: that is the reviewer's decision.
"""
from importlib import util
from pathlib import Path
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / name) for name in ("image", "tests/boot", "tests/installer")]

import boot_test  # noqa: E402
import early_boot_test  # noqa: E402
import guest_cases  # noqa: E402
import vm_install_test  # noqa: E402
from ferox_image import candidate, fixtures  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from ferox_image.lock import decode  # noqa: E402


def procedures() -> dict[str, str]:
    """Every procedure whose receipts are about a built image, with its present revision."""
    spec = util.spec_from_file_location("check_live_root", ROOT / "scripts/check-live-root.py")
    live_root = util.module_from_spec(spec)
    spec.loader.exec_module(live_root)
    guests = sorted((ROOT / "tests/boot").glob("live_*_test.py"))
    return {boot_test.PROCEDURE: boot_test.procedure_revision(), vm_install_test.PROCEDURE: vm_install_test.procedure_revision(),
            live_root.PROCEDURE[0]: live_root.procedure_revision(),
            early_boot_test.PROCEDURE[0]: early_boot_test.procedure_revision(),
            **{path.name: guest_cases.procedure_revision(path) for path in guests}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", type=Path)
    parser.add_argument("receipts", type=Path, nargs="+", metavar="RECEIPT")
    args = parser.parse_args()
    try:
        built = candidate.verify(args.image, decode((ROOT / "image/inputs.lock.json").read_bytes()))
        wanted = candidate.candidate_of(built, procedures())
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    good, found = candidate.eligible(wanted, [(str(path), json.loads(path.read_bytes())) for path in args.receipts])
    register = fixtures.decode((ROOT / "tests/boot/fixtures.json").read_bytes())
    found += [problem for path in args.receipts for problem in fixtures.misused(register, json.loads(path.read_bytes()))]
    for problem in found:
        print(f"ERROR: {problem}", file=sys.stderr)
    print(f"{len(good)} of {len(args.receipts)} receipts are eligible for a review of image {wanted.digest}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
