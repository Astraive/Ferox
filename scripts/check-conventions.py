#!/usr/bin/env python3
"""Validate a Ferox commit message or PR title without rewriting it."""
from pathlib import Path
import argparse
import re
import sys

TYPES = r"(?:feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)"
TITLE = re.compile(rf"{TYPES}\([a-z0-9][a-z0-9-]*\): (?P<message>\S(?:.*\S)?)")
TICKET = re.compile(r"\[[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+\]")
TRAILING_BRACKET = re.compile(r"(?:^| )(?P<suffix>\[[^\[\]]*\]?)$")
TICKET_LIKE = re.compile(r"([A-Za-z][A-Za-z0-9]*)[-_]")
COAUTHOR = re.compile(r"^\s*co-authored-by\s*:", re.IGNORECASE)
CLAUDE = "Co-authored-by: Claude <noreply@anthropic.com>"  # The one co-author line that may end a message.
SCISSORS = "# ------------------------ >8 ------------------------"
FORMAT = "type(scope): message [TICKET-ID] (the ticket suffix is optional)"


def validate(text: str, *, title_only: bool) -> list[str]:
    lines = text.splitlines()
    match = TITLE.fullmatch(lines[0]) if lines else None
    errors = []
    if not match or (title_only and lines != [text]):
        errors.append(f"subject must match {FORMAT}")
    else:
        message = match["message"]
        bracket = TRAILING_BRACKET.search(message)
        if bracket:
            suffix = bracket["suffix"]
            inner = suffix[1:].removesuffix("]")
            candidate = TICKET_LIKE.match(inner)
            is_ticket = candidate and (" " not in inner) and (
                candidate[1].isupper() or any(char.isdecimal() for char in inner)
            )
            if is_ticket and (not TICKET.fullmatch(suffix) or suffix == message):
                errors.append(f"invalid ticket suffix or missing message; expected {FORMAT}")
    # Git's own comments below the message do not count as its last line.
    body = text.partition("\n" + SCISSORS)[0].splitlines()
    kept = [number for number, line in enumerate(body, 1) if line.strip() and not line.startswith("#")]
    errors.extend(
        f"line {number}: Co-authored-by is only permitted as this last line: {CLAUDE}"
        for number, line in enumerate(body, 1)
        if COAUTHOR.match(line) and (line != CLAUDE or number != kept[-1])
    )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--message-file", type=Path)
    source.add_argument("--title")
    args = parser.parse_args()
    try:
        text = args.title if args.title is not None else args.message_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        print(f"ERROR: cannot read commit message: {error}", file=sys.stderr)
        return 2
    errors = validate(text, title_only=args.title is not None)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
