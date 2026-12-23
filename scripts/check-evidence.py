#!/usr/bin/env python3
"""Sort the test receipts of one built image: which may be reviewed as evidence about it, and why the others may not.

    check-evidence.py IMAGE RECEIPT...    IMAGE: the directory with the result of scripts/build-iso.sh

The result has to agree with its build receipt, and that with the input lock and with one commit. A receipt has to name the image's digest, the commit it was built from, a complete target, and a test procedure as it
is in this checkout, and to have been seen with registered firmware. A virtual machine with KVM and a firmware has to be the one that the boot and recovery evidence
matrix names. Exit status 1 when something does not agree. Eligible is not accepted: that is the reviewer's decision.
"""
from importlib import util
from pathlib import Path
import argparse
import json
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "docs/architecture/target-contract/boot-and-recovery-evidence-matrix.md"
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


def matrix_targets(text: str) -> dict[str, list[str]]:
    """What the matrix says about the machine of each F1 row, by firmware: the values in code marks."""
    table = text.partition("\n## F1 targets\n")[2].partition("\n#")[0]
    rows = re.findall(r"^\| `BOOT-KVM-(BIOS|UEFI)` \|(.*)$", table, re.MULTILINE)
    targets = {firmware.lower(): re.findall(r"`([^`]+)`", cells) for firmware, cells in rows}
    # The machine has three values, and a firmware has one or two files.
    if len(rows) != 2 or [len(targets.get(name, [])) for name in ("bios", "uefi")] != [4, 5]:
        raise ValueError(f"{MATRIX.name} has no complete table of the F1 targets")
    return targets


def other_machine(targets: dict[str, list[str]], receipt: dict) -> list[str]:
    """The matrix's values that a receipt lacks. Only a machine with KVM that starts through its firmware has a row."""
    seen = receipt["target"].get("configuration") or ""
    firmware = re.search(r", accelerator kvm\b.*, firmware (bios|uefi) \[", seen)
    return [value for value in targets[firmware[1]] if not re.search(re.escape(value) + r"(?=[],) ])", seen)] if firmware else []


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
    receipts = [(str(path), json.loads(path.read_bytes())) for path in args.receipts]
    good, found = candidate.eligible(wanted, receipts)
    register = fixtures.decode((ROOT / "tests/boot/fixtures.json").read_bytes())
    found += [problem for _, receipt in receipts for problem in fixtures.misused(register, receipt)]
    targets = matrix_targets(MATRIX.read_text(encoding="utf-8"))
    found += [f"{name}: the matrix has another machine; it says {', '.join(other)}"
              for name, receipt in receipts if (other := other_machine(targets, receipt))]
    for problem in found:
        print(f"ERROR: {problem}", file=sys.stderr)
    print(f"{len(good)} of {len(args.receipts)} receipts are eligible for a review of image {wanted.digest}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
