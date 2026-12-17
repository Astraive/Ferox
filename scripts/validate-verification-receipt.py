#!/usr/bin/env python3
"""Validate one local receipt's shape without judging or following its evidence."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError


SCHEMA = Path(__file__).resolve().parents[1] / "tests" / "verification" / "receipt.schema.json"
FORMATS = FormatChecker()


@FORMATS.checks("date-time", raises=ValueError)
def check_calendar_timestamp(value):
    # The schema restricts the encoding to UTC; this checks the calendar.
    if isinstance(value, str):
        datetime.fromisoformat(value)
    return True


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def reject_non_json_number(_value):
    raise ValueError("non-finite JSON number")


def pointer(parts):
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts) or "/"


def diagnostics(errors):
    findings = set()
    for error in errors:
        path = tuple(error.absolute_path)
        if error.validator == "required":
            for field in error.validator_value:
                if field not in error.instance:
                    findings.add((pointer((*path, field)), "required field is missing"))
        elif error.validator == "const" and path == ("schemaVersion",):
            findings.add((pointer(path), "unsupported receipt version"))
        else:
            # Do not echo potentially private receipt contents into the diagnostic.
            findings.add((pointer(path), f"does not meet schema constraint: {error.validator}"))
    return sorted(findings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", help="path to a local UTF-8 JSON receipt, or - for standard input")
    args = parser.parse_args()

    try:
        with SCHEMA.open(encoding="utf-8") as source:
            schema = json.load(source)
        Draft202012Validator.check_schema(schema)
    except (OSError, ValueError, SchemaError):
        print("/: the bundled receipt schema could not be loaded", file=sys.stderr)
        return 2

    try:
        if args.receipt == "-":
            text = sys.stdin.buffer.read().decode("utf-8")
        else:
            text = Path(args.receipt).read_text(encoding="utf-8")
    except UnicodeError:
        print("/: receipt must be UTF-8", file=sys.stderr)
        return 1
    except OSError:
        print("/: could not read the receipt", file=sys.stderr)
        return 2

    try:
        receipt = json.loads(
            text, object_pairs_hook=reject_duplicate_keys, parse_constant=reject_non_json_number
        )
    except json.JSONDecodeError as error:
        print(f"/: invalid JSON at line {error.lineno}, column {error.colno}", file=sys.stderr)
        return 1
    except (ValueError, RecursionError) as error:
        print(f"/: {error}", file=sys.stderr)
        return 1

    findings = diagnostics(Draft202012Validator(schema, format_checker=FORMATS).iter_errors(receipt))
    if findings:
        for field, reason in findings:
            print(f"{field}: {reason}", file=sys.stderr)
        return 1

    print(json.dumps({
        "schemaValid": True,
        "criterionId": receipt["criterionId"],
        "targetId": receipt["target"]["id"],
        "verdict": receipt["observation"]["verdict"],
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
