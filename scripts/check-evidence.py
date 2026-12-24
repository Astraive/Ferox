#!/usr/bin/env python3
"""Sort the test receipts of one built image: which may be reviewed as evidence about it, and why the others may not.

    check-evidence.py IMAGE RECEIPT...    IMAGE: the directory with the result of scripts/build-iso.sh

The result has to agree with its build receipt, and that with the input lock and with one commit. A receipt has to name the image's digest, the commit it was built from, a complete target, and a test procedure as it
is in this checkout, and to have been seen with registered firmware. A virtual machine with KVM and a firmware has to be
the one that the boot and recovery evidence matrix names, and each of its two F1 machines needs at least one receipt. A
receipt of an installation or a restore has to fit exactly one of its F2 rows, with the disks.
Exit status 1 when something does not agree. Eligible is not accepted: that is the reviewer's decision.
"""
from hashlib import sha256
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
    guests = [*sorted((ROOT / "tests/boot").glob("live_*_test.py")),
              *(ROOT / f"tests/{name}_test.py" for name in ("installer/vm_choices", "installer/vm_disks", "installer/vm_interrupted", "recovery/vm_restore"))]
    return {boot_test.PROCEDURE: boot_test.procedure_revision(), vm_install_test.PROCEDURE: vm_install_test.procedure_revision(),
            live_root.PROCEDURE[0]: live_root.procedure_revision(),
            early_boot_test.PROCEDURE[0]: early_boot_test.procedure_revision(),
            "preserve_check.py": sha256((ROOT / "tests/recovery/preserve_check.py").read_bytes()).hexdigest(),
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


def install_rows(text: str) -> dict[str, list[str]]:
    """The F2 rows of the matrix for an installation and its restore, by firmware: the values in code marks."""
    table = text.partition("\n## F2 targets\n")[2].partition("\n#")[0]
    rows = re.findall(r"^\| `INSTALL-VM` and `RESTORE-VM`, (BIOS|UEFI) \|(.*)$", table, re.MULTILINE)
    found = {firmware.lower(): re.findall(r"`([^`]+)`", cells) for firmware, cells in rows}
    if len(rows) != 2 or {len(values) for values in found.values()} != {7}:
        raise ValueError(f"{MATRIX.name} has no complete table of the F2 targets")
    return found


def fitting_rows(rows: dict[str, list[str]], receipt: dict) -> list[str]:
    """The F2 rows whose every value is in the receipt's target."""
    seen = receipt["target"].get("configuration") or ""
    return [firmware for firmware, values in rows.items()
            if all(re.search(rf"(?<![\w.]){re.escape(value)}(?=[],) ]|$)", seen) for value in values)]


def without_row(rows: dict[str, list[str]], receipts: list[tuple[str, dict]]) -> list[str]:
    """Receipts of an installation or a restore whose machine and disks are not those of exactly one row."""
    return [f"{name}: fits {len(fitting)} rows of the F2 targets, not one" for name, receipt in receipts
            if receipt.get("criterionId") in ("INSTALL-VM", "RESTORE-VM") and len(fitting := fitting_rows(rows, receipt)) != 1]


def firmware_of(receipt: dict) -> str | None:
    """The firmware of a machine that the matrix has a row for: one with KVM that starts through its firmware."""
    seen = re.search(r", accelerator kvm\b.*, firmware (bios|uefi) \[", receipt["target"].get("configuration") or "")
    return seen and seen[1]


def other_machine(targets: dict[str, list[str]], receipt: dict) -> list[str]:
    """The matrix's values that a receipt lacks."""
    seen = receipt["target"].get("configuration") or ""
    return [value for value in targets.get(firmware_of(receipt), []) if not re.search(re.escape(value) + r"(?=[],) ])", seen)]


def other_machines(targets: dict[str, list[str]], receipts: list[tuple[str, dict]]) -> list[str]:
    """What the receipts of one image say against the matrix. A firmware without any compared receipt is a finding too, so
    that receipts which describe their machine in another way do not pass unseen."""
    compared = {firmware_of(receipt) for _, receipt in receipts}
    return [f"{name}: the matrix has another machine; it says {', '.join(other)}"
            for name, receipt in receipts if (other := other_machine(targets, receipt))] + [
        f"no receipt could be compared with BOOT-KVM-{firmware.upper()} of the matrix" for firmware in targets if firmware not in compared]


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
    found += [f"{name}: {problem}" for name, receipt in receipts for problem in fixtures.misused(register, receipt)]
    matrix = MATRIX.read_text(encoding="utf-8")
    found += other_machines(matrix_targets(matrix), receipts) + without_row(install_rows(matrix), receipts)
    for problem in found:
        print(f"ERROR: {problem}", file=sys.stderr)
    print(f"{len(good)} of {len(args.receipts)} receipts are eligible for a review of image {wanted.digest}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
