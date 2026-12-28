#!/usr/bin/env python3
"""Run the evidence cases that need the pinned Arch build root. Works inside such a root only, as root.

  run_cases.py [TICKET...]                  compare with tests/toolchain/records and packages; print each record that differs
  run_cases.py --receipts DIR --revision R  also write one verification receipt per case

These are ordinary evidence cases (docs/project/management/delivery/evidence-records.md). They are kept apart,
because the results are only the same where the tools are the pinned ones. See make-root.sh.
"""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import os
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "evidence"), str(HERE)]

import evidence  # noqa: E402

evidence.RECORDS = HERE / "records"
TARGET = {"id": "pinned-build-root", "modality": "synthetic",
          "configuration": "The tools of the pinned Arch snapshot in a chroot without network, on a hosted Linux "
                           "runner; small samples, no image, virtual machine or hardware"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tickets", nargs="*", metavar="TICKET")
    parser.add_argument("--receipts", type=Path, metavar="DIR")
    parser.add_argument("--revision", help="the commit that is checked out")
    args = parser.parse_args()
    if not Path("/var/lib/pacman/local").is_dir() or os.geteuid() != 0:
        parser.error("this is not the pinned build root, or not as root")
    # Each: the file with the committed record, its tickets, and what makes its content. A package runs as a whole.
    found = [(evidence.record_path(ticket), (ticket,), lambda path=path, ticket=ticket: evidence.record(path, ticket))
             for path, ticket in evidence.load(HERE / "cases")]
    found += [(evidence.package_path(path), tickets,
               lambda path=path, tickets=tickets: evidence.package_record(path, tickets))
              for path, tickets in evidence.load_packages(HERE / "packages")]
    found = [row for row in found if not args.tickets or {ticket.id for ticket in row[1]} & set(args.tickets)]
    if not found:
        parser.error("no such ticket")
    if args.receipts:
        args.receipts.mkdir(parents=True)
    failed = False
    for committed, _, make in found:
        result = make()
        place = committed.relative_to(evidence.ROOT).as_posix()
        rows = [(f"{place}#/tickets/{number}/cases", row) for number, row in enumerate(result["tickets"])] \
            if "tickets" in result else [(f"{place}#/cases", result)]
        for _, row in rows:
            row["target"] = TARGET
        text = evidence.spell(result)
        current = committed.is_file() and committed.read_text(encoding="utf-8") == text
        failed |= not current
        for pointer, row in rows:
            failed |= any(case["verdict"] != "Pass" for case in row["cases"])
            print(f"{row['criterionId']}: " + ", ".join(f"{case['id']} {case['verdict']}" for case in row["cases"]))
            if args.receipts:
                now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                for receipt in evidence.receipts(row, args.revision, now, pointer):
                    name = receipt["criterionId"].lower().replace("/", "-")
                    (args.receipts / f"{name}-receipt.json").write_text(evidence.spell(receipt), encoding="utf-8")
        if not current:
            print(f"{committed.name} is missing or stale. The record of this run is:\n{text}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
