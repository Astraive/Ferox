"""Exercise only the actual plan survey, with synthetic device facts and no device access."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

INSTALLER = Path(__file__).resolve().parents[2] / "image/profile/airootfs/usr/local/bin/ferox-install"
DISK = "/dev/fixture"
# Deliberately not a naming convention for the partitions. PARTN and the parent
# are reported by the stand-in, not guessed from a device path suffix.
ROWS = (
    f"{DISK} disk 8:0",
    f"/dev/fixture-boot part 8:1 1 {DISK}",
    f"/dev/fixture-esp part 8:2 2 {DISK}",
    f"/dev/fixture-system part 8:3 3 {DISK}",
)
TABLE = "/dev/fixture1: start=1\n/dev/fixture2: start=2\n/dev/fixture3: start=3"
SIGNATURES = ("fixture 0x200 gpt", "fixture 0x1fe PMBR", "fixture-esp 0x52 vfat FEROX_EFI abcd",
              "fixture-system 0x10040 btrfs ferox root-id")

MOCKS = r"""
lsblk() {
    case "$*" in
        "-nrpo NAME,TYPE $disk") awk '{print $1, $2}' <<<"$rows" ;;
        "-nrpo NAME,TYPE,MAJ:MIN,PARTN,PKNAME $disk") printf '%s\n' "$rows" ;;
        "--pairs --paths --noheadings --output NAME,TYPE,MAJ:MIN,PARTN,PKNAME $disk") printf '%s\n' "$pairs_rows" ;;
        *) printf 'unexpected lsblk request: %s\n' "$*" >&2; return 125 ;;
    esac
    return "$enumeration_status"
}
sfdisk() {
    [[ "$*" == "--dump $disk" ]] || return 125
    printf '%s\n' "$fixture_table"
}
blkid() {
    if [[ "$*" == "-p -s PTTYPE -o value $disk" ]]; then
        say gpt; return
    fi
    [[ $# == 4 && "$1 $2 $3" == "-p -o export" ]] || return 125
    case "$4" in
        "$disk") say PTTYPE=gpt; [[ -z "$whole_number" ]] || say "$whole_number" ;;
        /dev/fixture-boot) say PART_ENTRY_NAME=ferox-bios ;;
        /dev/fixture-esp) printf '%s\n' PART_ENTRY_NAME=ferox-efi TYPE=vfat LABEL=FEROX_EFI UUID=abcd ;;
        /dev/fixture-system) printf '%s\n' PART_ENTRY_NAME=ferox-root TYPE=btrfs LABEL=ferox "UUID=$root_id"
            [[ -z "$root_number" ]] || say "$root_number" ;;
        *) return 125 ;;
    esac
}
# These functions stand in for every kernel-identity read. No actual stat, readlink,
# cat, udev, loop or sysfs operation can escape the restricted fake PATH.
stat() {
    [[ "$1 $2 $3 $4" == "-L --format %F|%t:%T --" && $# == 5 && "$PROOF" == 1 ]] || return 125
    case "$5" in
        /dev/fixture) say "$ROOT_STAT"; return "$ROOT_STAT_STATUS" ;;
        /dev/fixture-system) say "$CHILD_STAT"; return "$CHILD_STAT_STATUS" ;;
        *) return 125 ;;
    esac
}
readlink() {
    [[ "$1 $2" == "-e --" && $# == 3 && "$PROOF" == 1 ]] || return 125
    case "$3" in
        /sys/dev/block/8:0) say "$ROOT_LINK"; return "$ROOT_LINK_STATUS" ;;
        /sys/dev/block/8:3)
            if [[ "$CHANGE_LINK" == 1 && -e "$LINK_TRACE" ]]; then
                say /sys/devices/virtual/block/other/fixture-system
            else
                : > "$LINK_TRACE"; say "$CHILD_LINK"
            fi
            return "$CHILD_LINK_STATUS" ;;
        *) return 125 ;;
    esac
}
cat() {
    [[ "$1" == -- && $# == 2 && "$PROOF" == 1 ]] || return 125
    case "$2" in
        "$ROOT_LINK/dev") say "$ROOT_DEV"; return "$ROOT_DEV_STATUS" ;;
        "$CHILD_LINK/dev") say "$CHILD_DEV"; return "$CHILD_DEV_STATUS" ;;
        "$CHILD_LINK/partition") say "$KERNEL_PART"; return "$KERNEL_PART_STATUS" ;;
        *) return 125 ;;
    esac
}
same_disk() {
    if [[ "$DISK_SEQUENCE" == changed ]]; then
        return 1
    elif [[ "$DISK_SEQUENCE" == after && -e "$DISK_TRACE" ]]; then
        return 1
    fi
    : > "$DISK_TRACE"
}
disk_bytes() { case "$1" in "$disk") say 1000 ;; *) say 100 ;; esac; }
look_at() {
    case "$1:$2:$3" in
        /dev/fixture-boot::ferox-bios) holds=empty ;;
        /dev/fixture-esp:vfat:ferox-efi) holds=EFI ;;
        /dev/fixture-system:btrfs:ferox-root) holds=$root_holds ;;
        *) return 125 ;;
    esac
    used=0
}
"""

WIPEFS = """#!/bin/bash
[[ "$1 $2 $3" == "--noheadings --output DEVICE,OFFSET,TYPE,LABEL,UUID" ]] || exit 125
shift 3
printf '%s\n' "$@" >"$WIPEFS_ARGUMENTS"
[[ -z "$SIGNATURES" ]] || printf '%s\n' "$SIGNATURES"
exit "$SIGNATURE_STATUS"
"""


def pairs_row(row):
    """Convert legacy synthetic rows; malformed input stays malformed.

    Real --pairs output keeps each optional empty field as an explicit name="".
    """
    parts = row.split()
    if len(parts) == 3:
        parts += ["", ""]
    elif len(parts) == 4:
        parts = parts[:3] + (["", parts[3]] if parts[3].startswith("/") else [parts[3], ""])
    if len(parts) != 5:
        return "malformed fixture row"
    return " ".join(f'{key}="{value}"' for key, value in zip(("NAME", "TYPE", "MAJ:MIN", "PARTN", "PKNAME"), parts))


class PlanOrderTest(unittest.TestCase):
    def survey(self, rows=ROWS, signatures=SIGNATURES, *, enum_status=0, signature_status=0, root_id="root-id",
               root_holds="Ferox Linux (prototype)", allow_loop=False, table=TABLE,
               root_number="PART_ENTRY_NUMBER=3", whole_number="", pair_rows=None, proof=None,
               disk_sequence="same"):
        source = INSTALLER.read_text()
        # The exact survey section makes the numbered current-state rows and
        # signature lines. Exclude the layout renderer, all entry points and
        # all real probe functions. The new plan-only enumerator, if present,
        # is defined between the plan heading and make_plan.
        block = source.split("# The table as it is on the disk, also when the kernel has not read it again.\n", 1)[1]
        block = block.split("    # The last MiB is left for the table's copy.", 1)[0]
        heading = source.split("# --- The plan ", 1)[1].partition("\n")[2]
        plan_helpers = heading.split("make_plan() {", 1)[0]
        names = ("say", "die", "disk_and_partitions", "property")
        definitions = [re.search(rf"^{name}\(\) \{{[^\n]+$", source, re.M).group() for name in names]
        script = "\n".join(("set -euo pipefail", "shopt -s inherit_errexit", *definitions, plan_helpers, MOCKS,
                            'disk=$1; rows=$2; enumeration_status=$3; root_id=$4; root_holds=$5; fixture_table=$6; root_number=$7; whole_number=$8; pairs_rows=$9',
                            "survey() {", "local number=0 node probed table type name holds used line",
                            block, "}", "survey"))
        with tempfile.TemporaryDirectory(prefix="ferox-plan-order-") as temporary:
            bin_path = Path(temporary) / "bin"
            bin_path.mkdir()
            for name in ("awk", "grep", "wc", "sort", "cut", "sed", "sha256sum", "tr", "xargs"):
                program = shutil.which(name)
                self.assertIsNotNone(program)
                (bin_path / name).symlink_to(program)
            wipefs = bin_path / "wipefs"
            wipefs.write_text(WIPEFS)
            wipefs.chmod(0o755)
            args = Path(temporary) / "arguments"
            expected = {"ROOT_STAT": "block special file|8:0", "CHILD_STAT": "block special file|8:3",
                        "ROOT_LINK": "/sys/devices/virtual/block/fixture",
                        "CHILD_LINK": "/sys/devices/virtual/block/fixture/fixture-system",
                        "ROOT_DEV": "8:0", "CHILD_DEV": "8:3", "KERNEL_PART": "3"}
            settings = expected | {f"{key}_STATUS": "0" for key in expected} | {"CHANGE_LINK": "0"}
            if proof is not None:
                settings.update(proof)
            result = subprocess.run([shutil.which("bash"), "--noprofile", "--norc", "-c", script, "survey",
                                     DISK, "\n".join(rows), str(enum_status), root_id, root_holds, table, root_number, whole_number,
                                     "\n".join(pairs_row(row) for row in rows) if pair_rows is None else "\n".join(pair_rows)],
                                    env=settings | {"PATH": str(bin_path), "LC_ALL": "C", "SIGNATURES": "\n".join(signatures),
                                         "PROOF": "1" if proof is not None else "0", "LINK_TRACE": str(Path(temporary) / "link"),
                                         "DISK_TRACE": str(Path(temporary) / "disk"), "DISK_SEQUENCE": disk_sequence,
                                         "SIGNATURE_STATUS": str(signature_status), "WIPEFS_ARGUMENTS": str(args),
                                         "FEROX_INSTALL_TEST_LOOP": "1" if allow_loop else "0"},
                                    capture_output=True, text=True, timeout=15)
            return result, args.read_text().splitlines() if args.exists() else []

    def test_permuted_enumeration_and_signatures_give_same_survey(self):
        original, paths = self.survey()
        contrast, contrast_paths = self.survey((ROWS[0], ROWS[3], ROWS[1], ROWS[2]), tuple(reversed(SIGNATURES)))
        self.assertEqual((original.returncode, contrast.returncode), (0, 0), original.stderr + contrast.stderr)
        self.assertEqual(contrast.stdout, original.stdout)
        self.assertEqual(paths, [row.split()[0] for row in ROWS])
        self.assertEqual(contrast_paths, paths)
        self.assertIn("now.4.name=ferox-root\n", contrast.stdout)
        self.assertIn("now.4.holds=Ferox Linux (prototype)\n", contrast.stdout)
        signatures = [line.split("=", 1)[1] for line in contrast.stdout.splitlines()
                      if line.startswith("now.signature.")]
        self.assertEqual(signatures, sorted(SIGNATURES))

    def test_changed_probe_facts_are_not_equal(self):
        original, _ = self.survey()
        for signatures, root_id in ((SIGNATURES[:-1] + ("fixture-system 0x10040 btrfs ferox other-id",), "root-id"),
                                     (SIGNATURES + (SIGNATURES[-1],), "root-id"),
                                     (SIGNATURES[:2] + ("fixture-esp 0x52 vfat FEROX  EFI abcd",) + SIGNATURES[3:], "root-id"),
                                     (SIGNATURES, "other-id")):
            with self.subTest(signatures=signatures, root_id=root_id):
                other, _ = self.survey(signatures=signatures, root_id=root_id)
                self.assertEqual(other.returncode, 0, other.stderr)
                self.assertNotEqual(other.stdout, original.stdout)
        wrong, _ = self.survey(root_holds="files, but no system that is recognised")
        self.assertEqual(wrong.returncode, 0, wrong.stderr)
        self.assertNotEqual(wrong.stdout, original.stdout)
        duplicate, _ = self.survey(signatures=SIGNATURES + (SIGNATURES[-1],))
        self.assertEqual([line.split("=", 1)[1] for line in duplicate.stdout.splitlines()
                          if line.startswith("now.signature.")], sorted(SIGNATURES + (SIGNATURES[-1],)))

    def test_numeric_order_without_path_suffix_assumption(self):
        rows = (ROWS[0], ROWS[1].replace(" 1 /dev/", " 10 /dev/"), ROWS[2], ROWS[3])
        result, paths = self.survey((rows[2], rows[0], rows[1], rows[3]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(paths, [DISK, "/dev/fixture-esp", "/dev/fixture-system", "/dev/fixture-boot"])
        self.assertIn("now.4.name=ferox-bios\n", result.stdout)

    def test_missing_partition_and_no_signatures_are_not_fabricated(self):
        original, _ = self.survey()
        result, paths = self.survey(ROWS[:-1], ())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotEqual(result.stdout, original.stdout)
        self.assertEqual(paths, [row.split()[0] for row in ROWS[:-1]])
        self.assertIn("now.1.holds=a partition table that the kernel does not follow. Partitions in the table: 3", result.stdout)
        self.assertNotIn("now.signature.", result.stdout)

    def test_incomplete_invalid_or_ambiguous_enumeration_refuses(self):
        cases = (
            (ROWS[1:], 0), (ROWS + (ROWS[3],), 0),
            (ROWS[:3] + (f"/dev/fixture-system part 8:2 3 {DISK}",), 0),
            (ROWS[:3] + (f"/dev/fixture-system part 08:02 3 {DISK}",), 0),
            (ROWS[:3] + (f"/dev/fixture-system part 8:03 3 {DISK}",), 0),
            ((f"{DISK} disk 08:0",) + ROWS[1:], 0),
            ((f"{DISK} disk 8:00",) + ROWS[1:], 0),
            ((f"{DISK} disk 8:0:2",) + ROWS[1:], 0),
            (ROWS[:3] + (f"/dev/fixture-system part 8:-3 3 {DISK}",), 0),
            (ROWS[:3] + (f"/dev/fixture-system part 8:3 2 {DISK}",), 0),
            (ROWS[:3] + ("/dev/fixture-system part 8:3 3 /dev/other",), 0),
            (ROWS[:3] + (f"/dev/fixture-system part 8:3 {DISK}",), 0),
            (ROWS[:3] + ("/dev/fixture-system part 8:3 3",), 0),
            (ROWS[:3] + (f"/dev/fixture-system part 8:3 3 {DISK} extra",), 0),
            (ROWS[:3] + (f"/dev/fixture-system part  3 {DISK}",), 0),
            ((f"{DISK} disk 8:0 1 /dev/other",) + ROWS[1:], 0),
            ((f"{DISK} part 8:0",) + ROWS[1:], 0),
            (ROWS[:3] + (f"/dev/fixture-system part broken 3 {DISK}",), 0),
            (ROWS[:3] + (f"/dev/fixture-system crypt 8:3 3 {DISK}",), 0),
            (ROWS, 5),
        )
        for rows, status in cases:
            with self.subTest(rows=rows, status=status):
                result, paths = self.survey(rows, enum_status=status)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(paths, [], "must not ask wipefs about unknown topology")

    def test_direct_partition_number_agrees_when_reported(self):
        exact, _ = self.survey()
        absent, _ = self.survey(root_number="")
        self.assertEqual((exact.returncode, absent.returncode), (0, 0), exact.stderr + absent.stderr)
        self.assertEqual(absent.stdout, exact.stdout)  # existing unknown/damaged probe may have no number
        for value in ("PART_ENTRY_NUMBER=4", "PART_ENTRY_NUMBER=", "PART_ENTRY_NUMBER=03",
                      "PART_ENTRY_NUMBER=3\nPART_ENTRY_NUMBER=3", "PART_ENTRY_NUMBER=3\nPART_ENTRY_NUMBER="):
            with self.subTest(value=value):
                result, paths = self.survey(root_number=value)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(paths, [])
        result, paths = self.survey(whole_number="PART_ENTRY_NUMBER=1")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(paths, [])
        moved = ROWS[:3] + (f"/dev/fixture-system part 8:3 4 {DISK}",)
        result, paths = self.survey(moved)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(paths, [])

    def test_numbered_table_change_changes_existing_digest(self):
        original, _ = self.survey()
        moved = ROWS[:3] + (f"/dev/fixture-system part 8:3 4 {DISK}",)
        result, _ = self.survey(moved, root_number="PART_ENTRY_NUMBER=4",
                                table=TABLE.replace("/dev/fixture3:", "/dev/fixture4:"))
        self.assertEqual((original.returncode, result.returncode), (0, 0), original.stderr + result.stderr)
        self.assertNotEqual(result.stdout, original.stdout)
        def digest(text):
            return next(line for line in text.splitlines() if line.startswith("now.table-sha256="))
        self.assertNotEqual(digest(result.stdout), digest(original.stdout))

    def test_partition_numbers_fit_native_kernel_format(self):
        # Complete lsblk rows must obey the same number bound as the kernel
        # fallback, even when blkid cannot report a direct number.
        for number in ("2147483648", "4294967295", "9" * 40):
            rows = ROWS[:3] + (f"/dev/fixture-system part 8:3 {number} {DISK}",)
            for direct in ("", f"PART_ENTRY_NUMBER={number}"):
                with self.subTest(number=number, direct=direct):
                    result, paths = self.survey(rows, root_number=direct)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertEqual(paths, [], "must not query signatures for invalid partition numbers")

        # Synthetic format-boundary control, not a real kernel/device claim.
        rows = ROWS[:3] + (f"/dev/fixture-system part 8:3 2147483647 {DISK}",)
        result, paths = self.survey((rows[3], rows[2], rows[0], rows[1]),
                                    root_number="PART_ENTRY_NUMBER=2147483647")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(paths, [row.split()[0] for row in ROWS])
        self.assertIn("now.4.name=ferox-root\n", result.stdout)

    def test_device_numbers_fit_native_unsigned_format(self):
        for rows in (
                (f"{DISK} disk 4294967296:0",) + ROWS[1:],
                ROWS[:3] + (f"/dev/fixture-system part 8:4294967296 3 {DISK}",),
                ROWS[:3] + (f"/dev/fixture-system part 8:999999999999999999999999 3 {DISK}",)):
            with self.subTest(rows=rows):
                result, paths = self.survey(rows)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(paths, [])
        # These are synthetic format boundaries, not assertions that any real
        # kernel has a block device with the maximum printed unsigned integer.
        rows = (f"{DISK} disk 4294967295:0",) + ROWS[1:]
        result, paths = self.survey(rows)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(paths, [row.split()[0] for row in ROWS])

    def test_whole_disk_only_and_explicit_test_loop(self):
        result, paths = self.survey(ROWS[:1], ())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(paths, [DISK])
        self.assertNotIn("now.signature.", result.stdout)
        loops = (ROWS[0].replace(" disk ", " loop "), *ROWS[1:])
        result, paths = self.survey(loops)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(paths, [])
        result, paths = self.survey(loops, allow_loop=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(paths, [row.split()[0] for row in ROWS])

    def test_missing_optional_properties_use_only_the_bound_kernel_partition(self):
        expected, expected_paths = self.survey()
        self.assertEqual(expected.returncode, 0, expected.stderr)
        for suffix in (f" {DISK}", " 3", ""):
            with self.subTest(suffix=suffix):
                # The first raw blank PARTN collapsed into the parent on the hosted version.
                rows = (ROWS[2], ROWS[1], f"/dev/fixture-system part 8:3{suffix}", ROWS[0])
                actual, paths = self.survey(rows, proof={})
                self.assertEqual(actual.returncode, 0, actual.stderr)
                self.assertEqual(actual.stdout, expected.stdout)
                self.assertEqual(paths, expected_paths)

    def test_missing_properties_do_not_admit_an_unbound_kernel_partition(self):
        rows = (*ROWS[:3], f"/dev/fixture-system part 8:3 {DISK}")
        for proof in (None, {"ROOT_STAT_STATUS": "5"}, {"CHILD_STAT_STATUS": "5"},
                      {"ROOT_STAT": "regular file|8:0"}, {"CHILD_STAT": "block special file|8:4"},
                      {"ROOT_LINK_STATUS": "5"}, {"CHILD_LINK_STATUS": "5"},
                      {"ROOT_LINK": "/outside/fixture"}, {"CHILD_LINK": "/sys/devices/virtual/block/other/fixture-system"},
                      {"ROOT_DEV": "8:9"}, {"CHILD_DEV": "8:4"}, {"ROOT_DEV_STATUS": "5"}, {"CHILD_DEV_STATUS": "5"},
                      {"KERNEL_PART_STATUS": "5"}, {"KERNEL_PART": ""}, {"KERNEL_PART": "0"}, {"KERNEL_PART": "03"},
                      {"KERNEL_PART": "3 4"}, {"KERNEL_PART": "3\n4"}, {"KERNEL_PART": "2"}, {"CHANGE_LINK": "1"}):
            with self.subTest(proof=proof):
                result, paths = self.survey(rows, proof=proof)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(paths, [], "must not probe signatures with an unbound partition")

    def test_reported_optional_properties_must_agree_with_kernel_identity(self):
        for row in ("/dev/fixture-system part 8:3 4", "/dev/fixture-system part 8:3 03",
                    "/dev/fixture-system part 8:3 /dev/other"):
            with self.subTest(row=row):
                result, paths = self.survey((*ROWS[:3], row), proof={})
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(paths, [])

    def test_pairs_shape_must_preserve_all_fields_without_evaluation(self):
        original = tuple(pairs_row(row) for row in ROWS)
        for bad in (original[-1].replace(' PARTN="3"', ''), original[-1] + ' PARTN="3"',
                    original[-1].replace('PARTN=', 'PART_NO='), original[-1].replace('NAME=', 'TYPE=', 1),
                    original[-1].replace('8:3', '08:03'), original[-1].replace('fixture-system', r'fixture\x20system'),
                    original[-1].replace('fixture-system', '../system'), original[-1] + ' extra',
                    original[-1].replace('PKNAME="/dev/fixture"', 'PKNAME="/dev/other"')):
            with self.subTest(bad=bad):
                result, paths = self.survey(pair_rows=(*original[:3], bad), proof={})
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(paths, [])

    def test_disk_identity_change_refuses_survey_before_and_after_signatures(self):
        for status in ("changed", "after"):
            with self.subTest(status=status):
                result, _ = self.survey(disk_sequence=status)
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_failed_signature_probe_refuses(self):
        for signatures in (SIGNATURES, ()):
            with self.subTest(signatures=signatures):
                result, _ = self.survey(signatures=signatures, signature_status=7)
                self.assertNotEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
