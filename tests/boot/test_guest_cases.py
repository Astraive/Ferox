"""How the runner of the virtual machine tests keeps its scenarios apart. No machine is started."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guest_cases import main  # noqa: E402
from serial_vm import SerialTimeout  # noqa: E402


class ScenarioTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name) / "out"
        self.iso = Path(directory.name) / "image.iso"
        self.iso.write_bytes(b"not an image")

    def run_main(self, *options, broken="none"):
        """Three tests that start from one prepared value, as those of an installation start from one disk."""
        def prepare(cases):
            cases.value = 1

        def case(cases, name):
            cases.case(f"TEST/{name}", "Look at the value.", expected="1", require={"value": 1}, observed={"value": 2 if broken == name else cases.value})

        def first(cases):
            case(cases, "first")

        def second(cases):
            if broken == "end":
                raise SerialTimeout("the machine stopped answering")
            case(cases, "second")

        def third(cases):
            case(cases, "third")

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            status = main("", __file__, [prepare, first, second, third],
                          ["--iso", str(self.iso), "--firmware", "bios", "--accel", "kvm", "--out", str(self.out), *options], always=(prepare,))
        if status == 2:
            return status, {}, errors.getvalue()
        receipts = json.loads((self.out / "receipts.json").read_text())
        self.assertEqual(len(list(self.out.glob("*-receipt.json"))), len(receipts))
        return status, {receipt["criterionId"]: receipt["observation"]["verdict"] for receipt in receipts}, errors.getvalue()

    def test_one_that_fails_does_not_hide_the_others(self):
        self.assertEqual(self.run_main()[:2], (0, {"TEST/first": "Pass", "TEST/second": "Pass", "TEST/third": "Pass"}))
        self.assertEqual(self.run_main(broken="second")[:2], (1, {"TEST/first": "Pass", "TEST/second": "Fail", "TEST/third": "Pass"}))
        self.assertEqual(self.run_main(broken="end")[:2], (1, {"TEST/first": "Pass", "RUN/second": "Fail", "TEST/third": "Pass"}))

    def test_one_alone_gives_the_same_result(self):
        self.assertEqual(self.run_main("--only", "third")[:2], (0, {"TEST/third": "Pass"}))
        self.assertEqual(self.run_main("--only", "third,first")[:2], (0, {"TEST/first": "Pass", "TEST/third": "Pass"}))
        status, _, errors = self.run_main("--only", "fourth")
        self.assertEqual(status, 2)
        self.assertIn("The scenarios are prepare, first, second, third.", errors)


if __name__ == "__main__":
    unittest.main()
