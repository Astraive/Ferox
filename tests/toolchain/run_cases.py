#!/usr/bin/env python3
"""Run the evidence cases that need the pinned Arch build root. Works inside such a root only, as root.

  run_cases.py [TICKET...]                  compare with tests/toolchain/records; print each record that differs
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
    found = [(path, ticket) for path, ticket in evidence.load(HERE / "cases")
             if not args.tickets or ticket.id in args.tickets]
    if not found:
        parser.error("no such ticket")
    if args.receipts:
        args.receipts.mkdir(parents=True)
    failed = False
    for path, ticket in found:
        result = evidence.record(path, ticket) | {"target": TARGET}
        committed = evidence.record_path(ticket)
        current = committed.is_file() and committed.read_text(encoding="utf-8") == evidence.spell(result)
        failed |= not current or any(case["verdict"] != "Pass" for case in result["cases"])
        print(f"{ticket.id}: " + ", ".join(f"{case['id']} {case['verdict']}" for case in result["cases"])
              + ("" if current else f"; {committed.name} is missing or stale. The record of this run is:"))
        if not current:
            print(evidence.spell(result))
        if args.receipts:
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            for receipt in evidence.receipts(result, args.revision, now,
                                             f"{committed.relative_to(evidence.ROOT).as_posix()}#/cases"):
                name = receipt["criterionId"].lower().replace("/", "-")
                (args.receipts / f"{name}-receipt.json").write_text(evidence.spell(receipt), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
