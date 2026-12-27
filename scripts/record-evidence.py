#!/usr/bin/env python3
"""Run the evidence cases of Ferox tickets. See docs/project/management/delivery/evidence-records.md.

Without an option, write tests/evidence/records/TICKET.json and tests/evidence/packages/PACKAGE.json again. Names of
tickets limit any run to them; one ticket of a package stands for the package.
"""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests/evidence"))

import evidence  # noqa: E402


def commit() -> str:
    def git(*arguments):
        return subprocess.run(["git", "-C", evidence.ROOT, *arguments], check=True, stdout=subprocess.PIPE,
                              text=True).stdout.strip()

    if git("status", "--porcelain"):
        raise SystemExit("ERROR: the checkout has changes, so no commit describes what would run")
    return git("rev-parse", "HEAD")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tickets", nargs="*", metavar="TICKET")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--check", action="store_true", help="only compare with the committed records")
    only.add_argument("--receipts", type=Path, metavar="DIR",
                      help="compare, and write a verification receipt for each case to a new directory")
    args = parser.parse_args()
    wanted = set(args.tickets)
    # Each: the file to write, its tickets, and what makes its content.
    found = [(evidence.record_path(ticket), (ticket,), lambda path=path, ticket=ticket: evidence.record(path, ticket))
             for path, ticket in evidence.load()]
    found += [(evidence.package_path(path), tickets,
               lambda path=path, tickets=tickets: evidence.package_record(path, tickets))
              for path, tickets in evidence.load_packages()]
    if unknown := wanted - {ticket.id for _, tickets, _ in found for ticket in tickets}:
        parser.error(f"no cases for {', '.join(sorted(unknown))}")
    found = [row for row in found if not wanted or wanted & {ticket.id for ticket in row[1]}]
    if args.receipts:
        revision = commit()
        args.receipts.mkdir(parents=True)

    failed = False
    for target, _, make in found:
        result = make()
        place = target.relative_to(evidence.ROOT).as_posix()
        rows = [(f"{place}#/tickets/{number}/cases", row) for number, row in enumerate(result["tickets"])] \
            if "tickets" in result else [(f"{place}#/cases", result)]
        state = ""
        if not (args.check or args.receipts):
            target.write_text(evidence.spell(result), encoding="utf-8")
        elif not target.is_file() or target.read_text(encoding="utf-8") != evidence.spell(result):
            state, failed = "; the record is missing or stale", True
        for pointer, row in rows:
            if args.receipts and not state:  # they point to the committed record, so it has to hold what they say
                now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                for receipt in evidence.receipts(row, revision, now, pointer):
                    name = receipt["criterionId"].lower().replace("/", "-")
                    (args.receipts / f"{name}-receipt.json").write_text(evidence.spell(receipt), encoding="utf-8")
            failed |= any(case["verdict"] != "Pass" for case in row["cases"])
            print(f"{row['criterionId']}: " + ", ".join(f"{case['id']} {case['verdict']}" for case in row["cases"])
                  + state)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
