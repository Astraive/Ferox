"""The ledger of F2 names every receipt of the installation, no other, and a published ticket for each draft."""
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs/project/evidence/f2-ledger.md").read_text(encoding="utf-8")
PUBLISHED, DRAFTS = TEXT.split("## The published tickets")[1].split("## Drafts and published tickets")
RECEIPTS = [one for path in sorted((ROOT / "tests/installer/observed").glob("*-receipts.json"))
            for one in json.loads(path.read_text(encoding="utf-8"))]
SEEN = {one["criterionId"] for one in RECEIPTS}


def cited(text):
    """The receipts in code marks, such as `INS-013/cut-*`; a draft's bare ID is not one."""
    return set(re.findall(r"`((?:INS|REC|VER|DOCX)-\d{3}/[a-z0-9*-]+|INSTALL-VM|RESTORE-VM|PRESERVE-USER-DATA)`", text))


class F2LedgerTest(unittest.TestCase):
    def test_every_cited_receipt_exists(self):
        self.assertEqual([name for name in sorted(cited(TEXT)) if not any(fnmatchcase(one, name) for one in SEEN)], [])

    def test_every_receipt_belongs_to_a_draft(self):
        names = cited(DRAFTS) | {"INSTALL-VM", "RESTORE-VM"}
        self.assertEqual([one for one in sorted(SEEN) if not any(fnmatchcase(one, name) for name in names)], [])

    def test_the_receipts_are_as_described(self):
        self.assertIn(f"{len(RECEIPTS)} receipts, all Pass", TEXT)
        self.assertEqual({one["observation"]["verdict"] for one in RECEIPTS}, {"Pass"})
        for value in {one["source"]["revision"] for one in RECEIPTS} | {one["subject"]["sha256"] for one in RECEIPTS}:
            self.assertIn(value, TEXT)

    def test_each_draft_has_one_row_and_a_published_ticket(self):
        rows = re.findall(r"^\| `([A-Z]+-\d{3})` \|.*\| ([^|]*) \|$", DRAFTS, re.MULTILINE)
        self.assertEqual([name for name, _ in rows], [*(f"INS-{number:03}" for number in range(1, 22)),
                                                     *(f"REC-{number:03}" for number in range(1, 12)), "VER-006", "VER-007", "DOCX-002"])
        self.assertEqual([name for name, ticket in rows if not re.search(r"#\d+", ticket)], [])
        self.assertEqual(sorted(int(number) for number in re.findall(r"^\| [A-Z0-9]+-\d{3} \[#(\d+)\]", PUBLISHED, re.MULTILINE)),
                         [417, 438, 441, *range(475, 484)])


if __name__ == "__main__":
    unittest.main()
