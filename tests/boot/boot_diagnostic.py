#!/usr/bin/env python3
"""Say in one bounded record how far a start came and why it went no further, without values of the computer that ran it.

    boot_diagnostic.py RESULT...       RESULT: the --out directory of boot_test.py; writes boot-diagnostic.json into it
    boot_diagnostic.py --check FILE... compare records with schemas/boot-diagnostic.schema.json

attempts.py decides how far the start came. This adds the artifact, one word for the kind of failure and the few lines that show
it. The words are the vocabulary of the schema:

    usable-shell           a shell of the live system answered a fresh question
    not-started            no machine ran
    firmware-failed        the firmware started nothing
    loader-failed          a boot loader ran, and did not hand over to a kernel with its initial archive
    kernel-failed          the kernel stopped before the first program of the initial archive
    early-mount-failed     the initramfs lacked one of its own file systems or its console
    root-selection-failed  the medium or its packed root was not found, not accepted or not mounted
    target-init-failed     the live root was there, and its first programs failed
    console-timeout        the live root started, and no shell answered in the time that it had
    stage-timeout          the time was over at an earlier stage
    observation-lost       the test stopped, or the console or the machine itself was lost

The stage after the last verified one is only named as the next, never as reached.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True

import attempts
import boot_test
import trace_view

SCHEMA = Path(__file__).resolve().parents[2] / "schemas/boot-diagnostic.schema.json"
LINES, LENGTH = 12, 200  # an excerpt has at most so many lines, each with at most so many characters
# What ISOLINUX, GRUB, systemd-boot and the kernel's EFI stub say when they cannot go on. trace_view knows only what ends a start.
LOADER = re.compile(r"Could not find kernel image.*|.*Failed to load (?:ldlinux|COM32|libcom32).*|.*No DEFAULT or UI configuration directive found.*"
                    r"|(?:Loading )?\S+\.\.\. ?failed:.*|error: (?:file|disk) .*|error: you need to load the kernel first.*"
                    r"|Error (?:loading|opening|preparing|reading|registering) .*|Failed to (?:execute|start|open|load) .*|EFI stub: ERROR.*|.*Failed to handle fs_proto.*")
KINDS = {"firmware-route": "firmware-failed", "loader": "loader-failed", "kernel": "kernel-failed", "early-userspace": "early-mount-failed",
         "live-medium": "root-selection-failed", "live-root": "root-selection-failed", "root-transfer": "root-selection-failed"}
CONSOLE_STAGES = ("shell-prompt", "answer")
SECRET = re.compile(r"(?i)\b([\w-]*(?:password|passwd|passphrase|secret|token|psk|credential|api[-_]?key|private[-_]?key)s?)(\s*[=:]\s*)(?!<secret>)\S+")
IDENTITY = ((re.compile(r"(?i)\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b"), "<hardware address>"),
            (re.compile(r"(?i)\b((?:serial(?: ?number)?|machine-id)\s*[=:]\s*)\S+"), r"\1<private>"),
            (re.compile(r"(\w+://)[^/\s@]+@"), r"\1<secret>@"))


def cleaned(text: str) -> tuple[str, int]:
    text, count = SECRET.subn(r"\1\2<secret>", text)
    for pattern, word in IDENTITY:
        text, more = pattern.subn(word, text)
        count += more
    return text, count


def loader_line(shown: list[tuple[float, str, str]], after: float) -> tuple[float, str] | None:
    return next(((time, text) for time, kind, text in shown if kind == "rx" and time >= after and LOADER.fullmatch(text.strip())), None)


def diagnose(data: bytes | None, *, artifact: dict[str, str], target: str, source: str, stages: str = "image", private=(), **known) -> dict:
    """One record. `data` is a transcript of serial_vm.py, `private` the values that say who and where this computer is, and
    `known` what attempts.classify has to be told."""
    found = attempts.classify(data, stages, **known)
    shown = trace_view.lines(trace_view.events(data)[0]) if data else []
    outcome, cause, failure = found["outcome"], found["cause"], found["failure"]
    stage, line = failure and failure["stage"], failure and failure["text"]
    began = {row["stage"]: row.get("seconds", 0) for row in found["stages"] if row["state"] == "confirmed"}
    # The handover of a loader has two parts, the kernel and its initial archive.
    if outcome == "unverified" and cause == "observation" and found["lastConfirmed"] in ("firmware-route", "loader") and (
            said := loader_line(shown, began["firmware-route"])):
        outcome, cause, stage, line = "guest-failed", "guest", "loader", said[1].strip()
    if outcome == "guest-failed":
        kind = KINDS.get(stage, "target-init-failed")
        if stage == "early-userspace" and not re.search(r"STOP at mounts: ", line):
            kind = "kernel-failed"  # the archive could not be read, or its first program did not run
    elif outcome == "unverified":
        kind = "observation-lost" if cause != "observation" else \
            "console-timeout" if found["nextUnknown"] in CONSOLE_STAGES else "stage-timeout"
    else:
        kind = outcome
    lines = excerpt(shown, line)
    # Only these can hold something of the computer or of a person. The other fields are words of this file and digests.
    texts = [artifact["name"], line or "", *(text for _, text in lines)]
    secret = [cleaned(text) for text in texts]
    (name, said, *shorter), hidden = attempts.redacted([text for text, _ in secret], private)
    return {
        "schemaVersion": "1.0", "artifact": {"name": name, "sha256": artifact["sha256"]}, "target": target, "source": source,
        "classification": kind, "cause": cause, "lastVerifiedStage": found["lastConfirmed"], "nextStage": found["nextUnknown"],
        "failure": {"stage": stage, "text": said[:LENGTH]} if outcome == "guest-failed" else None,
        "excerpt": [{"seconds": time, "text": text[:LENGTH]} for (time, _), text in zip(lines, shorter)],
        "redactions": hidden + sum(count for _, count in secret),
        "capture": trace_view.look(data)[0]["capture"]["sha256"] if data else None}


def excerpt(shown: list[tuple[float, str, str]], line: str | None) -> list[tuple[float, str]]:
    """The console's lines that lead to the failure, or to the end when nothing failed. What was typed is left out."""
    said = [(time, text.strip()) for time, kind, text in shown if kind == "rx" and text.strip()]
    if line is not None:
        last = next((number for number, (_, text) in enumerate(said) if text == line.strip()), None)
        said = said[:last + 1] if last is not None else said
    return said[-LINES:]


def of_receipt(directory: Path) -> dict:
    """The record of one boot test, from the receipt and the transcript that it left."""
    receipt = json.loads((directory / "receipt.json").read_text(encoding="utf-8"))
    told = json.loads((directory / "diagnostic.json").read_text(encoding="utf-8"))["classification"]
    trace = directory / "transcript.jsonl"
    known = {"interrupted": told["reason"]} if told["cause"] == "harness" else \
        {"prelaunch": {name: told[name] for name in ("cause", "reason")}} if told["outcome"] == "not-started" else {}
    subject = receipt["subject"]
    return diagnose(trace.read_bytes() if trace.exists() and "prelaunch" not in known else None, source=receipt["source"]["revision"],
                    artifact={"name": subject["identity"], "sha256": subject["sha256"]}, target=receipt["target"]["id"],
                    private=private(directory), stages="fixture" if len(told["stages"]) == len(attempts.STAGES["fixture"]) else "image", **known)


def private(out: Path, *places: Path) -> set[str]:
    return boot_test.private(argparse.Namespace(subject=places[0] if places else out / "image", out=out, build_receipt=None))


def check(paths: list[Path]) -> int:
    from jsonschema import Draft202012Validator  # only the records' form needs it
    schema = Draft202012Validator(json.loads(SCHEMA.read_text(encoding="utf-8")))
    status = 0
    for path in paths:
        for error in schema.iter_errors(json.loads(path.read_text(encoding="utf-8"))):
            print(f"ERROR: {path.name}: /{'/'.join(map(str, error.absolute_path))}: {error.validator}", file=sys.stderr)
            status = 1
    print(f"{len(paths)} boot diagnostics compared with {SCHEMA.name}")
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        return check(args.paths)
    for directory in args.paths:
        record = of_receipt(directory)
        (directory / "boot-diagnostic.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print("BOOT-DIAGNOSTIC " + json.dumps(record, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
