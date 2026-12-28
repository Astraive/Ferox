# Evidence records

Many tickets ask for a named deliverable with a reference case and a contrasting case that a reviewer can repeat. An evidence record is that deliverable. It holds what the production code did with committed fixtures, with one verdict per case.

A record is not a [receipt](verification-receipts.md). It has no time and no commit, so it can be compared byte for byte on every pull request. The script can turn a fresh run into receipts for the checked-out commit.

## Add a ticket

1. Put new inputs in `tests/evidence/fixtures/`, or use files that exist.
2. Add `tests/evidence/cases/osb_022.py`, named after the ticket. Import the production code; do not write a second version of it here.

   ```python
   """OSB-022: native versions survive the writer unchanged."""
   import evidence
   from ferox_image.lock import decode

   ticket = evidence.Ticket(
       "OSB-022", "Round-trip golden fixture",        # the ticket's deliverable
       limits=("What this does not show.",))
   LOCK = "tests/evidence/fixtures/input-lock.json"   # paths from the repository root

   @ticket.contrasting("Use an unquoted number in place of the version string.",
                       expected="Reject coercion with the affected package key.",
                       require={"refused": [{"code": "wrong-type", "path": "/packages/4/version",
                                             "subject": "image:core/leaf", "related": []}]},
                       inputs=(LOCK,))
   def unquoted_number(work):
       data = evidence.changed(work / "input-lock.json", "number.json",
                               lambda lock: lock["packages"][4].update(version=10.04))
       return {"refused": evidence.refusals(lambda: decode(data))}
   ```

   Add an `@ticket.reference(...)` case the same way. Both roles are required, and each may have several cases. `require` may not be empty.
3. Run `python3 scripts/record-evidence.py OSB-022` and read `tests/evidence/records/osb-022.json`. Commit it with the case.

### Tickets of one work package

Tickets that share code and fixtures can share one file, `tests/evidence/packages/PACKAGE.py`. It has one `Ticket` object for each, with its own cases, and lists them in `tickets = (...)`. The record is `PACKAGE.json` beside it. Everything else here applies to it too. Packages that need the pinned Arch tools are in `tests/toolchain/packages/`, such as [media_boot_paths.py](../../../../tests/toolchain/packages/media_boot_paths.py).

## How it works

- Each case runs in its own temporary directory, which holds only copies of its `inputs`, under the last part of their names. Two inputs with the same last part are refused; put them in a directory and name that. The record lists the SHA-256 of every input by its path in the repository, and of every file the case wrote by its path in the directory.
- The case returns what it observed. The verdict is **Pass** when every entry of `require` was observed with exactly that JSON value (`true` is not `1`), and **Fail** otherwise. Extra entries are kept in the record, so return the details a reviewer needs.
- An observation must be the same on every computer. Leave out times, temporary paths and random values, and delete a file whose bytes vary.
- `procedure.revision` is the SHA-256 of the case file.
- The default target is `synthetic`: repository tools on local fixtures. Results of a build or a virtual machine cannot be repeated this way; they need receipts of their own.

## Check it

```sh
python3 scripts/record-evidence.py --check            # or name tickets
python3 -B -m unittest discover -s tests/evidence
python3 scripts/record-evidence.py --receipts DIR     # compare too, and write one receipt per case; needs a clean checkout
```

The [tools workflow](../../../../.github/workflows/image-tools.yml) runs the test and validates the receipts on every pull request. A stale record, a missing one or a failed case stops it. After an intended change, write the records again and review the difference; a new verdict or observation is a new claim.

The reviewer's decision belongs in the pull request or the issue, not in the record.
