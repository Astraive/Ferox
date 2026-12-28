"""Every evidence record must be what its cases show today, with a pass for each case."""
from pathlib import Path
import tempfile
import unittest

import evidence

CASE = """
import evidence
ticket = evidence.Ticket("DEMO-001", "Demonstration", limits=("made up",))

@ticket.reference("Read.", expected="It is there.", require={"text": "a"}, inputs=("LICENSE",))
def read(work):
    (work / "copy.txt").write_text("a")
    return {"text": WANTED, "files": sorted(path.name for path in work.iterdir())}

@ticket.contrasting("Read.", expected="It is there.", require={"number": 1}, inputs=())
def number(work):
    return {"number": 1}
"""


class RecordTest(unittest.TestCase):
    def test_records_are_current_and_pass(self):
        tickets = evidence.load()
        self.assertEqual({path.name for path in evidence.RECORDS.iterdir()},
                         {evidence.record_path(ticket).name for _, ticket in tickets})
        for path, ticket in tickets:
            with self.subTest(ticket.id):
                result = evidence.record(path, ticket)
                self.assertEqual([case["verdict"] for case in result["cases"]], ["Pass"] * len(ticket.cases))
                self.assertEqual(evidence.record_path(ticket).read_text(encoding="utf-8"), evidence.spell(result),
                                 "stale; run scripts/record-evidence.py and review the difference")

    def test_package_records_are_current_and_pass(self):
        packages = evidence.load_packages()
        self.assertEqual({path.name for path in evidence.PACKAGES.glob("*.json")},
                         {evidence.package_path(path).name for path, _ in packages})
        for path, tickets in packages:
            with self.subTest(path.stem):
                result = evidence.package_record(path, tickets)
                self.assertEqual({case["verdict"] for row in result["tickets"] for case in row["cases"]}, {"Pass"})
                self.assertEqual(evidence.package_path(path).read_text(encoding="utf-8"), evidence.spell(result),
                                 "stale; run scripts/record-evidence.py and review the difference")


class FrameworkTest(unittest.TestCase):
    def run_case(self, text: str, name: str = "demo_001.py") -> dict:
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / name).write_text(text)
            (path, ticket), = evidence.load(Path(directory))
            return evidence.record(path, ticket)

    def test_a_case_sees_only_its_inputs_and_leaves_output_digests(self):
        case = self.run_case(CASE.replace("WANTED", "'a'"))["cases"][0]
        self.assertEqual((case["verdict"], case["observed"]["files"]), ("Pass", ["LICENSE", "copy.txt"]))
        self.assertEqual((list(case["inputs"]), list(case["outputs"])), (["LICENSE"], ["copy.txt"]))

    def test_inputs_are_recorded_by_their_place_in_the_repository(self):
        inputs = '("tests/evidence/fixtures/pinned-inputs", "image/inputs.json")'
        case = self.run_case(CASE.replace("WANTED", "'a'").replace('("LICENSE",)', inputs))["cases"][0]
        self.assertEqual(case["observed"]["files"], ["copy.txt", "inputs.json", "pinned-inputs"])
        self.assertEqual(list(case["inputs"]), ["image/inputs.json",
                                                "tests/evidence/fixtures/pinned-inputs/index-entries.json",
                                                "tests/evidence/fixtures/pinned-inputs/inputs.json"])

    def test_two_inputs_of_one_name_are_refused(self):
        inputs = '("tests/evidence/fixtures/pinned-inputs/inputs.json", "image/inputs.json")'
        with self.assertRaisesRegex(ValueError, "DEMO-001 read has two inputs of one name"):
            self.run_case(CASE.replace('("LICENSE",)', inputs))

    def test_a_case_has_to_require_something(self):
        with self.assertRaisesRegex(ValueError, "DEMO-001 number requires nothing"):
            self.run_case(CASE.replace('{"number": 1}, inputs', "{}, inputs"))

    def test_only_the_exact_value_passes(self):
        for observed, verdict in (("1", "Pass"), ("True", "Fail"), ("1.0", "Fail"), ("'1'", "Fail")):
            with self.subTest(observed):
                text = CASE.replace("WANTED", "'a'").replace('return {"number": 1}', f'return {{"number": {observed}}}')
                self.assertEqual(self.run_case(text)["cases"][1]["verdict"], verdict)

    def test_a_wrong_observation_is_recorded_as_a_failure(self):
        self.assertEqual(self.run_case(CASE.replace("WANTED", "'b'"))["cases"][0]["verdict"], "Fail")

    def test_a_ticket_needs_both_roles_and_its_own_file(self):
        text = CASE.replace("WANTED", "'a'")
        with self.assertRaisesRegex(ValueError, "needs a reference and a contrasting case"):
            self.run_case(text.replace("ticket.contrasting", "ticket.reference"))
        with self.assertRaisesRegex(ValueError, "holds DEMO-001"):
            self.run_case(text, "demo_002.py")

    def test_receipts_keep_each_verdict_apart(self):
        result = self.run_case(CASE.replace("WANTED", "'b'"))
        first, second = evidence.receipts(result, "0" * 40, "2026-01-02T03:04:05Z", "demo.json#/cases")
        self.assertEqual((first["observation"]["verdict"], second["observation"]["verdict"]), ("Fail", "Pass"))
        self.assertIn('"text":"b"', first["observation"]["result"])
        self.assertEqual(second["observation"]["evidencePointer"], "demo.json#/cases/1")

    def test_a_package_names_each_ticket_once(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "demo.py").write_text(CASE + "tickets = (ticket, ticket)\n")
            with self.assertRaisesRegex(ValueError, "demo.py has one ticket twice"):
                evidence.load_packages(Path(directory))


if __name__ == "__main__":
    unittest.main()
