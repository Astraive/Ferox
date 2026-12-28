"""OSB-247: a candidate is complete only with every row that is in scope."""
import evidence
from ferox_image import candidate, targets

ticket = evidence.Ticket(
    "OSB-247", "Candidate row coverage report",
    limits=("Made-up receipts and the real policy. It says what a candidate was built for, not that a row was seen to start: that is the matter of "
            "the test receipts, and of scripts/check-evidence.py --f1-coverage.",))
POLICY = "image/targets.json"
BIOS, UEFI, SECURE = "x86_64-bios", "x86_64-uefi", "x86_64-uefi-secure-boot"


def receipt(*without: str) -> dict:
    """A receipt for both rows. Name a row to leave its loader's entries out."""
    entries = {BIOS: ("el-torito-bios", "mbr-boot-code"), UEFI: ("el-torito-uefi", "efi-system-partition")}
    return {"targets": [row for row in entries if row not in without],
            "firmware": [row.removeprefix("x86_64-") for row in entries if row not in without],
            "medium": {"transports": {name: "present" for row, names in entries.items() if row not in without for name in names}}}


def refused(policy, value) -> list[list]:
    return [[item["code"], item["subject"], item["related"]] for item in evidence.refusals(lambda: candidate.coverage(policy, value))]


@ticket.reference("Read all rows of the policy from the receipt of a candidate.",
                  expected="Required and excluded tuples stay distinct.",
                  require={"required": {BIOS: "covered", UEFI: "covered"}, "excluded": {SECURE: "not claimed"}, "complete": True},
                  inputs=(POLICY,))
def all_rows(work):
    report = candidate.coverage(targets.decode((work / "targets.json").read_bytes()), receipt())
    return {"required": {name: row["status"] for name, row in report["rows"].items() if row["decision"] == "included"},
            "excluded": {name: row["status"] for name, row in report["rows"].items() if row["decision"] != "included"},
            "complete": report["complete"], "report": report}


@ticket.contrasting("Leave the UEFI row out. Then name it, and leave only its entry on the medium out. In a last receipt claim the excluded row.",
                    expected="Keep the candidate incomplete even if another path passed.",
                    require={"noRow": [["incomplete-candidate", UEFI, ["targets", "firmware", "entry"]]],
                             "noEntry": [["incomplete-candidate", UEFI, ["entry"]]], "excluded": [["excluded-row", SECURE, []]]}, inputs=(POLICY,))
def absent_row(work):
    policy, entry, claimed = targets.decode((work / "targets.json").read_bytes()), receipt(), receipt()
    del entry["medium"]["transports"]["el-torito-uefi"]
    claimed["targets"].append(SECURE)
    return {"noRow": refused(policy, receipt(UEFI)), "noEntry": refused(policy, entry), "excluded": refused(policy, claimed)}
