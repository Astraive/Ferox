"""The evidence matrix names the virtual machines that the image tests really use."""
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("check_evidence", ROOT / "scripts/check-evidence.py")
CHECK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECK)
TEXT = CHECK.MATRIX.read_text(encoding="utf-8")


def receipt(configuration):
    return {"target": {"configuration": configuration}}


class MatrixTargetsTest(unittest.TestCase):
    def setUp(self):
        self.targets = CHECK.matrix_targets(TEXT)

    def test_committed_receipts_come_from_these_machines(self):
        seen = set()
        for path in sorted(ROOT.glob("tests/*/observed/*-receipts.json")):
            for one in json.loads(path.read_text(encoding="utf-8")):
                with self.subTest(path=path.name, criterion=one["criterionId"]):
                    self.assertEqual(CHECK.other_machine(self.targets, one), [])
                configuration = one["target"]["configuration"]
                seen |= {name for name in self.targets if f"accelerator kvm, firmware {name} [" in configuration}
        self.assertEqual(seen, {"bios", "uefi"})

    def test_another_machine_is_named(self):
        for firmware, values in self.targets.items():
            emulator, machine, accelerator, *files = values
            same = f"x86_64 {emulator} (Debian 1), {machine}, {accelerator} (requested kvm), firmware {firmware} [{', '.join(files)}], 2 vCPU"
            self.assertEqual(CHECK.other_machine(self.targets, receipt(same)), [])
            for value, other in ((emulator, f"{emulator}0"), (machine, f"{machine}0"), (files[-1], files[-1][:-1] + "x")):
                with self.subTest(firmware=firmware, other=other):
                    self.assertEqual(CHECK.other_machine(self.targets, receipt(same.replace(value, other))), [value])

    def test_other_routes_have_no_row(self):
        for configuration in ("QEMU 9.0.0, machine pc-q35-9.0, accelerator tcg, firmware uefi [x sha256 0], 2 vCPU",
                              "QEMU 9.0.0, machine pc-i440fx-9.0, accelerator kvm, direct start of vmlinuz-linux, 2 vCPU"):
            self.assertEqual(CHECK.other_machine(self.targets, receipt(configuration)), [])

    def test_each_firmware_needs_a_compared_receipt(self):
        def said(firmware, form="accelerator kvm"):
            emulator, machine, _, *files = self.targets[firmware]
            return firmware, receipt(f"x86_64 {emulator}, {machine}, {form}, firmware {firmware} [{', '.join(files)}], 2 vCPU")
        self.assertEqual(CHECK.other_machines(self.targets, [said("bios"), said("uefi")]), [])
        missing = "no receipt could be compared with BOOT-KVM-UEFI of the matrix"
        self.assertEqual(CHECK.other_machines(self.targets, [said("bios")]), [missing])
        self.assertEqual(CHECK.other_machines(self.targets, [said("bios"), said("uefi", "accel=kvm")]), [missing])

    def test_an_incomplete_table_is_refused(self):
        for text in (TEXT.replace("| `BOOT-KVM-UEFI` |", "| UEFI |"), TEXT.replace("`machine pc-q35-8.2`, ", "")):
            with self.assertRaises(ValueError):
                CHECK.matrix_targets(text)


class InstallRowsTest(unittest.TestCase):
    """The F2 rows, with the words that vm_install_test.py writes into its receipts."""

    def setUp(self):
        self.rows = CHECK.install_rows(TEXT)

    def configuration(self, firmware):
        emulator, machine, accelerator, _, memory, target, sentinel = self.rows[firmware]
        return (f"x86_64 {emulator}, {machine}, {accelerator} (requested kvm), firmware {firmware} [x sha256 0], {memory}, 2 vCPU, "
                f"no network card, {target}, {sentinel}")

    def test_a_receipt_of_the_install_test_fits_one_row(self):
        for firmware in self.rows:
            one = receipt(self.configuration(firmware)) | {"criterionId": "INSTALL-VM"}
            self.assertEqual(CHECK.fitting_rows(self.rows, one), [firmware])
            self.assertEqual(CHECK.without_row(self.rows, [("one", one)]), [])

    def test_another_disk_or_machine_fits_none(self):
        for old, new in (("12 GiB", "8 GiB"), ("virtio", "nvme"), ("12 GiB", "112 GiB"), ("3072 MiB", "2048 MiB"),
                         ("accelerator kvm", "accelerator tcg"), ("64 MiB random sentinel disk", "no other disk")):
            other = receipt(self.configuration("bios").replace(old, new)) | {"criterionId": "RESTORE-VM"}
            with self.subTest(new=new):
                self.assertEqual(CHECK.without_row(self.rows, [("other", other)]), ["other: fits 0 rows of the F2 targets, not one"])

    def test_other_criteria_are_not_judged(self):
        self.assertEqual(CHECK.without_row(self.rows, [("boot", receipt("anything") | {"criterionId": "BOOT-KVM/serial"})]), [])

    def test_an_incomplete_table_is_refused(self):
        with self.assertRaises(ValueError):
            CHECK.install_rows(TEXT.replace("`3072 MiB`", "3 GiB"))


class F1CoverageTest(unittest.TestCase):
    """Use the actual retained BIOS/UEFI receipt shapes as historical fixtures only."""

    def setUp(self):
        self.targets = CHECK.matrix_targets(TEXT)
        self.register = CHECK.fixtures.decode((ROOT / "tests/boot/fixtures.json").read_bytes())
        self.receipts = [(name, json.loads((ROOT / f"tests/boot/observed/boot-{name}-receipts.json").read_bytes())[0])
                         for name in ("bios", "uefi")]
        sample = self.receipts[0][1]
        self.identity = sample["subject"]["identity"]
        self.wanted = CHECK.candidate.Candidate(sample["subject"]["sha256"], sample["source"]["revision"],
                                               {sample["procedure"]["id"]: sample["procedure"]["revision"]})

    def report(self, receipts=None):
        return CHECK.f1_coverage(self.wanted, self.identity, self.targets, self.register,
                                 self.receipts if receipts is None else receipts)

    def replacement(self, field, value):
        from copy import deepcopy
        receipts = deepcopy(self.receipts)
        node = receipts[0][1]
        *parents, key = field.split(".")
        for name in parents:
            node = node[name]
        node[key] = value
        return receipts

    def test_exact_pair_observations_only_and_receipts_unchanged(self):
        before = json.dumps(self.receipts, sort_keys=True)
        result = self.report()
        self.assertTrue(result["complete"])
        self.assertEqual({name: row["status"] for name, row in result["rows"].items()},
                         {"BOOT-KVM-BIOS": "Pass observed", "BOOT-KVM-UEFI": "Pass observed"})
        self.assertFalse(result["unassigned"])
        self.assertIn("not acceptance", result["scope"])
        self.assertEqual(before, json.dumps(self.receipts, sort_keys=True))

    def test_other_criteria_do_not_supply_missing_rows(self):
        other = self.replacement("criterionId", "OSB-176/ordinary-start")[0]
        result = self.report([other, self.receipts[1]])
        self.assertFalse(result["complete"])
        self.assertEqual(result["rows"]["BOOT-KVM-BIOS"]["status"], "Absent")
        self.assertEqual(result["rows"]["BOOT-KVM-UEFI"]["status"], "Pass observed")
        self.assertEqual([r["status"] for r in self.report([])["rows"].values()], ["Absent", "Absent"])

    def test_negative_verdicts_are_visible_and_do_not_count(self):
        for verdict in ("Fail", "Not run", "Not applicable"):
            with self.subTest(verdict=verdict):
                changed = self.replacement("observation.verdict", verdict)
                changed[0][1]["observation"]["rationale"] = "fixture-only reason"
                if verdict == "Not run":
                    # Native boot producer can state the intended ID but not
                    # have actually started QEMU or collected an image digest.
                    del changed[0][1]["subject"]["sha256"]
                    changed[0][1]["target"]["configuration"] = "x86_64 QEMU not started (), machine not started, accelerator not started (requested kvm)"
                result = self.report(changed)
                self.assertFalse(result["complete"])
                self.assertEqual(result["rows"]["BOOT-KVM-BIOS"]["status"], verdict)

    def test_exact_full_tuple_required_not_substrings(self):
        config = self.receipts[0][1]["target"]["configuration"]
        for old, new in (("2048 MiB", "12048 MiB"), ("2 vCPU", "12 vCPU"), ("no network card", "network card connected"),
                         ("Secure Boot off", "Secure Boot on"), ("ISO as read-only optical media", "ISO as writable optical media"),
                         ("accelerator kvm", "accelerator tcg"), ("requested kvm", "requested tcg"),
                         ("serial ttyS0,115200n8", "serial ttyS1,115200n8"), ("machine pc-i440fx-8.2", "machine pc-i440fx-8.20"),
                         ("QEMU 8.2.2", "QEMU 8.2.20"), (self.targets["bios"][-1], self.targets["bios"][-1][:-1] + "0"),
                         ("2 vCPU", "2 vCPU, attached disk")):
            with self.subTest(change=(old, new)):
                self.assertIn(old, config)
                result = self.report(self.replacement("target.configuration", config.replace(old, new)))
                self.assertFalse(result["complete"])
                self.assertEqual(result["rows"]["BOOT-KVM-BIOS"]["status"], "Unfit")

    def test_subject_source_procedure_schema_and_dirty_scope_are_bound(self):
        for field, value in (("subject.kind", "fixture"), ("subject.identity", "wrong.iso"), ("subject.sha256", "0" * 64),
                             ("source.revision", "0" * 40), ("procedure.id", "another-procedure"), ("procedure.revision", "0" * 64),
                             ("target.modality", "synthetic"), ("observation.limitations", ["The checkout had local changes on top of the source revision."]),
                             ("observation.result", "Nothing was booted."), ("observation.evidencePointer", "facts.json"),
                             ("schemaVersion", 1), ("observation.capturedAt", "2026-02-31T00:00:00Z")):
            with self.subTest(field=field):
                result = self.report(self.replacement(field, value))
                self.assertFalse(result["complete"])
                self.assertEqual(result["rows"]["BOOT-KVM-BIOS"]["status"], "Unfit")
                self.assertTrue(result["rows"]["BOOT-KVM-BIOS"]["receipts"][0]["findings"])

    def test_declared_pass_needs_the_complete_producer_checkpoint(self):
        summary = self.receipts[0][1]["observation"]["result"]
        statements = (
            "Interactive shell proven:",
            summary.replace("os-release ID: ferox", "os-release ID: arch"),
            summary.replace("Failed units: none.", "Failed units: example.service."),
            summary.replace("Failed units: none.", "Failed units: unknown."),
            summary.replace(" Network links: lo.", ""),
            summary.replace("Network links: lo.", "Network links: lo, eth0."),
            summary.replace("Network links: lo.", "Network links: lo. Network links: lo."),
            summary.replace(" Default target, desktop sessions and profiles: multi-user.target.", ""),
            summary.replace("multi-user.target.", "graphical.target."),
            summary.replace("multi-user.target.", "multi-user.target, extra.profile."),
            summary.replace("systemd state: running.", "systemd state: surprise."),
            summary.replace("prompt at 23.8 s", "prompt at -23.8 s"),
            summary.replace("exact answer at 24.1 s", "exact answer at 23.0 s"),
            summary.replace("exact answer at 24.1 s", "exact answer at NaN s"),
            summary.replace("on attempt 1.", "on attempt 0."),
            summary.replace("on attempt 1.", "on attempt 4."),
            summary.replace("on attempt 1.", "on attempt 1.0."),
            summary + " Another os-release ID: arch.",
            summary.replace(self.wanted.revision, "0" * 40),
            summary.replace("0ce1ed301654ccde6bb0eb6b2ebb03dc", "not-a-build-id"),
        )
        for statement in statements:
            with self.subTest(statement=statement):
                self.assertNotEqual(statement, summary)
                result = self.report(self.replacement("observation.result", statement))
                self.assertFalse(result["complete"])
                self.assertEqual(result["rows"]["BOOT-KVM-BIOS"]["status"], "Unfit")

    def test_declared_checkpoint_types_and_optional_build_description(self):
        summary = self.receipts[0][1]["observation"]["result"]
        entry = self.report()["rows"]["BOOT-KVM-BIOS"]["receipts"][0]
        self.assertEqual(entry["checkpoint"], {"promptSeconds": 23.8, "answeredSeconds": 24.1, "attempts": 1,
                         "osReleaseId": "ferox", "systemdState": "running", "failedUnits": [], "networkLinks": ["lo"],
                         "defaultTarget": "multi-user.target", "build": {"id": "0ce1ed301654ccde6bb0eb6b2ebb03dc", "revision": self.wanted.revision}})
        # The producer records but does not judge degraded state, and the
        # build-description suffix appears only with --build-receipt.
        changed = summary.partition(" The ISO is the image of build")[0].replace("systemd state: running.", "systemd state: degraded.")
        result = self.report(self.replacement("observation.result", changed))
        self.assertTrue(result["complete"])
        checkpoint = result["rows"]["BOOT-KVM-BIOS"]["receipts"][0]["checkpoint"]
        self.assertEqual(checkpoint["systemdState"], "degraded")
        self.assertNotIn("build", checkpoint)

    def test_actual_current_producer_grammar_and_unemitted_facts(self):
        from copy import deepcopy
        facts = {name: {"status": status, "output": output} for name, status, output in (
            ("osRelease", 0, "ID=ferox"), ("systemState", 1, "degraded"), ("failedUnits", 0, ""),
            ("screen", 0, "live@ferox"), ("links", 0, "lo UNKNOWN"), ("choices", 2, "multi-user.target"), ("firmware", 0, "bios"))}
        record = {"challenge": {"promptSeconds": 12.35, "answeredSeconds": 12.36, "attempts": 3}, "guest": facts}
        self.assertIsNone(CHECK.boot_test.judge_guest(facts, "bios", "image"))
        declaration = CHECK.boot_test.summarize(record, None)
        result = self.report(self.replacement("observation.result", declaration))
        self.assertTrue(result["complete"])
        checkpoint = result["rows"]["BOOT-KVM-BIOS"]["receipts"][0]["checkpoint"]
        self.assertEqual(checkpoint["attempts"], 3)
        self.assertEqual(checkpoint["systemdState"], "degraded")
        # The producer omits links/choices with unavailable status even if
        # their output is plausible. Coverage refuses the incomplete summary.
        for name in ("links", "choices"):
            changed = deepcopy(record)
            changed["guest"][name]["status"] = 1
            summary = CHECK.boot_test.summarize(changed, None)
            self.assertFalse(self.report(self.replacement("observation.result", summary))["complete"])
        # Actual retained historical receipts are fixtures for the grammar,
        # never a passing pair for a changed current procedure digest.
        current = CHECK.candidate.Candidate(self.wanted.digest, self.wanted.revision,
                                            {CHECK.boot_test.PROCEDURE: CHECK.boot_test.procedure_revision()})
        self.assertNotEqual(current.procedures, self.wanted.procedures)
        stale = CHECK.f1_coverage(current, self.identity, self.targets, self.register, self.receipts)
        self.assertFalse(stale["complete"])
        self.assertEqual([r["status"] for r in stale["rows"].values()], ["Unfit", "Unfit"])

    def test_blank_criterion_is_unassigned_even_with_a_qualifying_pair(self):
        for value in ("", " ", "\t\n", " BOOT-KVM/serial "):
            with self.subTest(value=value):
                other = self.replacement("criterionId", value)[0]
                result = self.report([*self.receipts, other])
                self.assertFalse(result["complete"])
                self.assertEqual(len(result["unassigned"]), 1)
                self.assertTrue(result["unassigned"][0]["findings"])

    def test_exact_target_id_and_extra_unassigned_relevant_receipt(self):
        wrong = self.replacement("target.id", "x86_64-qemu-bios-kvm-disk")[0]
        result = self.report([*self.receipts, wrong])
        self.assertFalse(result["complete"])
        self.assertEqual(len(result["unassigned"]), 1)
        self.assertTrue(result["unassigned"][0]["findings"])

    def test_duplicates_and_conflicts_are_not_silently_reduced(self):
        same = self.receipts[0]
        self.assertEqual(self.report([*self.receipts, same])["rows"]["BOOT-KVM-BIOS"]["status"], "Duplicate")
        contrary = self.replacement("observation.verdict", "Fail")[0]
        result = self.report([*self.receipts, contrary])
        self.assertFalse(result["complete"])
        self.assertEqual(result["rows"]["BOOT-KVM-BIOS"]["status"], "Conflict")
        self.assertEqual([r["verdict"] for r in result["rows"]["BOOT-KVM-BIOS"]["receipts"]], ["Pass", "Fail"])

    def test_non_kvm_matrix_does_not_qualify(self):
        from copy import deepcopy
        targets = deepcopy(self.targets)
        targets["bios"][2] = "accelerator tcg"
        with self.assertRaises(ValueError):
            CHECK.f1_coverage(self.wanted, self.identity, targets, self.register, self.receipts)

    def test_generic_cli_without_boot_receipts_keeps_existing_eligibility(self):
        import contextlib
        import io
        import tempfile
        from copy import deepcopy
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for name, receipt in deepcopy(self.receipts):
                receipt["criterionId"] = "OSB-176/ordinary-start"
                path = Path(directory) / f"{name}.json"
                path.write_text(json.dumps(receipt))
                paths.append(str(path))
            output = io.StringIO()
            with patch.object(CHECK.candidate, "verify", return_value={"image": {"filename": self.identity}}), \
                    patch.object(CHECK.candidate, "candidate_of", return_value=self.wanted), \
                    patch.object(CHECK, "procedures", return_value=self.wanted.procedures), \
                    patch.object(CHECK, "f1_coverage", side_effect=AssertionError("generic checker must not require F1 coverage")), \
                    contextlib.redirect_stdout(output):
                status = CHECK.main(["fixture-only", *paths])
        self.assertEqual(status, 0)
        self.assertEqual(output.getvalue(), f"2 of 2 receipts are eligible for a review of image {self.wanted.digest}\n")

    def test_opt_in_cli_refuses_duplicate_json_keys_without_editing_receipt(self):
        import contextlib
        import io
        import tempfile
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            raw = b'{"criterionId":"BOOT-KVM/serial","criterionId":"other"}'
            path.write_bytes(raw)
            output, errors = io.StringIO(), io.StringIO()
            with patch.object(CHECK.candidate, "verify", return_value={"image": {"filename": self.identity}}), \
                    patch.object(CHECK.candidate, "candidate_of", return_value=self.wanted), \
                    patch.object(CHECK, "procedures", return_value=self.wanted.procedures), \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                status = CHECK.main(["--f1-coverage", "fixture-only", str(path)])
            self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(status, 1)
        self.assertIn("duplicate-key", errors.getvalue())
        self.assertEqual(output.getvalue(), "")

    def test_opt_in_cli_can_report_both_absent_without_receipts(self):
        import contextlib
        import io
        from unittest.mock import patch
        output = io.StringIO()
        with patch.object(CHECK.candidate, "verify", return_value={"image": {"filename": self.identity}}), \
                patch.object(CHECK.candidate, "candidate_of", return_value=self.wanted), \
                patch.object(CHECK, "procedures", return_value=self.wanted.procedures), contextlib.redirect_stdout(output):
            status = CHECK.main(["--f1-coverage", "fixture-only"])
        self.assertEqual(status, 1)
        self.assertEqual([r["status"] for r in json.loads(output.getvalue())["rows"].values()], ["Absent", "Absent"])


if __name__ == "__main__":
    unittest.main()
