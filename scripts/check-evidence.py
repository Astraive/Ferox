#!/usr/bin/env python3
"""Sort the test receipts of one built image: which may be reviewed as evidence about it, and why the others may not.

    check-evidence.py IMAGE RECEIPT...    IMAGE: the directory with the result of scripts/build-iso.sh
    check-evidence.py --earlier BUILD_RECEIPT IMAGE RECEIPT...    which receipts of an earlier build still hold for this image
    check-evidence.py --f1-coverage IMAGE [RECEIPT...]    explicit declared F1 serial boot coverage, with the receipt validator dependency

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
import math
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
from ferox_image.documents import Refusal, parse_json  # noqa: E402
from ferox_image.lock import decode  # noqa: E402


def procedures() -> dict[str, str]:
    """Every procedure whose receipts are about a built image, with its present revision."""
    spec = util.spec_from_file_location("check_live_root", ROOT / "scripts/check-live-root.py")
    live_root = util.module_from_spec(spec)
    spec.loader.exec_module(live_root)
    guests = [*sorted((ROOT / "tests/boot").glob("live_*_test.py")),
              *(ROOT / f"tests/{name}_test.py" for name in ("boot/early_mounts", "boot/firmware_boot", "boot/media_fault", "installer/vm_choices", "installer/vm_disks", "installer/vm_interrupted", "recovery/vm_restore"))]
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


def other_machines(targets: dict[str, list[str]], receipts: list[tuple[str, dict]], whole: bool = True) -> list[str]:
    """What the receipts of one image say against the matrix. When they are a whole set, a firmware without any compared
    receipt is a finding too, so that receipts which describe their machine in another way do not pass unseen."""
    compared = {firmware_of(receipt) for _, receipt in receipts}
    return [f"{name}: the matrix has another machine; it says {', '.join(other)}"
            for name, receipt in receipts if (other := other_machine(targets, receipt))] + [
        f"no receipt could be compared with BOOT-KVM-{firmware.upper()} of the matrix" for firmware in targets if whole and firmware not in compared]


# This summary grammar was reviewed against the successful-observation
# producer. A change to any of boot_test.PROCEDURE_FILES requires a fresh
# F1 coverage review, not guessing that the old declaration still means Pass.
F1_SERIAL_PROCEDURE_REVISION = "eb9ea1409b68bbe1d9e3106f9ff0550dfb61969d93c44fc5bda3e540c89a06aa"


def declared_shell_checkpoint(result, revision):
    """Read only the reviewed serial producer's complete declared Pass summary.

    The producer records (but does not judge) the systemd state. Its image
    judge requires Ferox, no failed units, only lo, multi-user.target and
    separately observed absence of desktop sessions and profiles.
    Exact times and attempt are declared rounded values, not raw timing
    or authentication of the fresh challenge. Neither the screen nor guest
    firmware fact or CLI total-timeout override is emitted in this summary.
    """
    seconds = r"(?:0|[1-9][0-9]*)\.[0-9]"
    grammar = (rf"Interactive shell proven: prompt at (?P<prompt>{seconds}) s, exact answer at (?P<answer>{seconds}) s on attempt (?P<attempt>[123])\. "
               r"os-release ID: ferox\. systemd state: (?P<state>initializing|starting|running|degraded|maintenance|stopping|offline|unknown)\. "
               r"Failed units: none\. Network links: lo\. Default target: multi-user\.target\. "
               r"Desktop sessions and profiles: none\."
               r"(?: The ISO is the image of build (?P<build>[0-9a-f]{32}), from commit (?P<source>[0-9a-f]{40}|[0-9a-f]{64})\.)?")
    declared = re.fullmatch(grammar, result)
    if not declared:
        raise ValueError("does not describe the complete qualifying serial shell checkpoint")
    prompt, answer = float(declared["prompt"]), float(declared["answer"])
    if not (math.isfinite(prompt) and math.isfinite(answer) and 0 <= prompt <= answer):
        raise ValueError("declares inconsistent serial checkpoint times")
    checkpoint = {"promptSeconds": prompt, "answeredSeconds": answer, "attempts": int(declared["attempt"]),
                  "osReleaseId": "ferox", "systemdState": declared["state"], "failedUnits": [],
                  "networkLinks": ["lo"], "defaultTarget": "multi-user.target", "desktopSessionsAndProfiles": []}
    if declared["build"] is not None:
        if declared["source"] != revision:
            raise ValueError("declared build description names another source revision")
        checkpoint["build"] = {"id": declared["build"], "revision": declared["source"]}
    return checkpoint


def f1_coverage(wanted, image_identity, targets, register, receipts):
    """Coverage of the declared F1 boot tuple, not acceptance or transcript authentication.

    Each required row needs exactly one eligible observed Pass. Other
    criteria cannot satisfy it, and multiple receipts are retained as a
    duplicate/conflict rather than choosing a winner. The exact current
    boot procedure binds the optical route's no-disk, host-CPU and fresh
    variable-store defaults; the receipt itself is not a host attestation.
    """
    if set(targets) != {"bios", "uefi"} or any(values[2:3] != ["accelerator kvm"] for values in targets.values()):
        raise ValueError("F1 coverage requires the two KVM matrix rows")
    if (boot_test.procedure_revision() != F1_SERIAL_PROCEDURE_REVISION or
            wanted.procedures.get(boot_test.PROCEDURE) != F1_SERIAL_PROCEDURE_REVISION):
        raise ValueError("F1 coverage requires the reviewed serial boot procedure revision")
    # The generic checker has no schema-validator dependency. Load the
    # existing strict validator only for explicit F1 review coverage.
    spec = util.spec_from_file_location("validate_receipt", ROOT / "scripts/validate-verification-receipt.py")
    validation = util.module_from_spec(spec)
    spec.loader.exec_module(validation)
    schema = json.loads(validation.SCHEMA.read_bytes())
    validation.Draft202012Validator.check_schema(schema)
    validator = validation.Draft202012Validator(schema, format_checker=validation.FORMATS)

    rows = {f"BOOT-KVM-{firmware.upper()}": {"targetId": f"x86_64-qemu-{firmware}-kvm-optical", "receipts": []}
            for firmware in ("bios", "uefi")}
    unassigned = []
    for name, receipt in receipts:
        criterion = receipt.get("criterionId") if isinstance(receipt, dict) else None
        if not isinstance(criterion, str) or not criterion.strip() or (criterion.strip() == "BOOT-KVM/serial" and criterion != criterion.strip()):
            unassigned.append({"name": name, "verdict": "Invalid", "findings": ["missing or malformed receipt criterion"]})
            continue
        if criterion != "BOOT-KVM/serial":
            continue
        target = receipt.get("target")
        target_id = target.get("id") if isinstance(target, dict) else None
        observation = receipt.get("observation")
        verdict = observation.get("verdict") if isinstance(observation, dict) else None
        entry = {"name": name, "verdict": verdict if isinstance(verdict, str) else "Invalid", "findings": []}
        findings = entry["findings"]
        firmware = next((fw for fw in ("bios", "uefi") if target_id == f"x86_64-qemu-{fw}-kvm-optical"), None)
        if firmware is None:
            findings.append("does not name an exact F1 optical target ID")
            unassigned.append(entry)
            continue
        rows[f"BOOT-KVM-{firmware.upper()}"]["receipts"].append(entry)
        shape = validation.diagnostics(validator.iter_errors(receipt))
        if shape:
            findings.extend(f"{path}: {reason}" for path, reason in shape)
            continue
        # Keep the candidate/registered-fixture checks from the existing
        # checker; the coverage-only constraints below are additional.
        _, refused = candidate.eligible(wanted, [(name, receipt)])
        findings.extend(f"{problem.code}: {problem.path}" for problem in refused)
        findings.extend(f"{problem.code}: {problem.path}" for problem in fixtures.misused(register, receipt))
        if receipt["subject"]["identity"] != image_identity:
            findings.append("does not name the candidate ISO filename")
        if receipt["target"]["modality"] != "vm":
            findings.append("does not name a VM observation")
        if receipt["procedure"]["id"] != boot_test.PROCEDURE:
            findings.append("does not name the serial boot procedure")
        if any("The checkout had local changes on top of the source revision." in text for text in observation["limitations"]):
            findings.append("the receipt declares local source changes")
        if verdict == "Pass":
            # The serial producer's successful receipt describes the fresh
            # shell challenge and names its transcript digest. Check the
            # declared witness shape, not the truth of a free-text assertion.
            try:
                entry["checkpoint"] = declared_shell_checkpoint(observation["result"], wanted.revision)
            except ValueError as error:
                findings.append(str(error))
            if not re.search(r"(?:^|, )transcript\.jsonl sha256 [0-9a-f]{64}$", observation["evidencePointer"]):
                findings.append("does not name a serial transcript digest")
        emulator, machine, accelerator, *files = targets[firmware]
        # Match the complete producer grammar, not independent substrings.
        # The matrix permits another package revision of the same QEMU version.
        expected = (rf"x86_64 {re.escape(emulator)} \([^()\r\n]+\), {re.escape(machine)}, "
                    rf"{re.escape(accelerator)} \(requested kvm\), firmware {firmware} \[{re.escape(', '.join(files))}\], "
                    r"Secure Boot off, ISO as read-only optical media, no network card, 2048 MiB, 2 vCPU, serial ttyS0,115200n8")
        if not re.fullmatch(expected, target["configuration"]):
            findings.append("declared machine does not exactly match the F1 tuple")

    for row in rows.values():
        entries = row["receipts"]
        if not entries:
            row["status"] = "Absent"
        elif len(entries) > 1:
            row["status"] = "Conflict" if len({entry["verdict"] for entry in entries}) > 1 else "Duplicate"
        elif entries[0]["verdict"] in ("Fail", "Not run", "Not applicable"):
            row["status"] = entries[0]["verdict"]
        else:
            row["status"] = "Pass observed" if entries[0]["verdict"] == "Pass" and not entries[0]["findings"] else "Unfit"
    return {"kind": "ferox-f1-boot-coverage", "image": {"identity": image_identity, "sha256": wanted.digest, "revision": wanted.revision},
            "scope": "Declared receipt coverage only, not acceptance, owner Go, host attestation, or authentication of the referenced transcript. "
                     "No-disk, host-CPU and fresh UEFI variable-store defaults are those of the bound boot procedure, not independently measured here. "
                     "The screen checkpoint, guest firmware observation and any CLI total-timeout override are not independently recorded in the summary.",
            "rows": rows, "unassigned": unassigned,
            "complete": not unassigned and all(row["status"] == "Pass observed" for row in rows.values())}


def complain(problems: list) -> None:
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", type=Path)
    parser.add_argument("receipts", type=Path, nargs="*", metavar="RECEIPT")
    parser.add_argument("--f1-coverage", action="store_true", help="report the two explicit F1 serial boot observations only; not an acceptance decision")
    parser.add_argument("--earlier", type=Path, metavar="BUILD_RECEIPT",
                        help="the receipt of the build that the test receipts are about; print which claims need a fresh result")
    args = parser.parse_args(argv)
    if not args.receipts and not args.f1_coverage:
        parser.error("the following arguments are required: RECEIPT")
    try:
        built = candidate.verify(args.image, decode((ROOT / "image/inputs.lock.json").read_bytes()))
        earlier = [parse_json(args.earlier.read_bytes())] if args.earlier else []
        wanted = candidate.candidate_of(built, procedures(), earlier)
    except (Refusal, OSError) as error:
        print("\n".join(f"ERROR: {line}" for line in str(error).splitlines()), file=sys.stderr)
        return 1
    if args.f1_coverage:
        try:
            receipts = [(str(path), parse_json(path.read_bytes())) for path in args.receipts]
            register = fixtures.decode((ROOT / "tests/boot/fixtures.json").read_bytes())
            matrix = MATRIX.read_text(encoding="utf-8")
            report = f1_coverage(wanted, built["image"]["filename"], matrix_targets(matrix), register, receipts)
        except (Refusal, OSError, ValueError, ImportError) as error:
            print(f"ERROR: cannot report F1 coverage: {error}", file=sys.stderr)
            return 1
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["complete"] else 1
    receipts = [(str(path), json.loads(path.read_bytes())) for path in args.receipts]
    register = fixtures.decode((ROOT / "tests/boot/fixtures.json").read_bytes())
    misused = [f"{name}: {problem}" for name, receipt in receipts for problem in fixtures.misused(register, receipt)]
    matrix = MATRIX.read_text(encoding="utf-8")
    machines, installed = other_machines(matrix_targets(matrix), receipts, whole=not earlier), without_row(install_rows(matrix), receipts)
    if earlier:
        table = candidate.invalidated(wanted, receipts, earlier[0], built)
        print(json.dumps(table, indent=2))
        complain(found := misused + machines + installed)
        return 1 if table["repeat"] or found else 0
    good, found = candidate.eligible(wanted, receipts)
    complain(found := [*found, *misused, *machines, *installed])
    print(f"{len(good)} of {len(args.receipts)} receipts are eligible for a review of image {wanted.digest}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
