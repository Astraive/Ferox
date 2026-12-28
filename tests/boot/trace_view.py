#!/usr/bin/env python3
"""Make a serial trace readable, and say how its capture ended. The trace itself is never changed.

    trace_view.py TRANSCRIPT [--receipt RECEIPT] [--redact RULES] [--view FILE] [--index FILE]

TRANSCRIPT is the transcript.jsonl of serial_vm.py. The view has one line for each line of the console, with the second at
which it began, and between them what was typed, what the test noted, silences and the end. The index has the
digest of the trace, and the lines that decide:

    complete    a shell answered a fresh question, nothing failed, and the capture has its end
    failed      the guest failed, or it reset or ended by itself, also after an answer
    incomplete  the capture was cut off, or nothing answered
    blocked     the trace or the receipt beside it does not say what was observed

Only a complete one is eligible as evidence of a usable console. RULES is a JSON list of {"pattern", "with", "why"}. A rule that
touches a line which decides is refused. Exit status 0 for a complete trace, 1 for another, 2 when a rule or a file is refused.
"""
from pathlib import Path
import argparse
import hashlib
import json
import math
import re
import sys

sys.dont_write_bytecode = True

from serial_vm import CAPTURE_LOST, MACHINE_LOST, TerminalText

SILENCE = 10  # seconds without output that the view shows
FAILURES = {
    "firmware-stopped": r".*BdsDxe: failed to (?:load|start) .*|.*BdsDxe: No bootable option.*|.*No bootable device.*",
    "loader-stopped": r".*grub rescue>.*",
    "early-stop": r".*live-root \S+ STOP at .*|.*[Ff]alling back to interactive prompt.*",
    "kernel-panic": r".*Kernel panic - not syncing.*",
    "emergency": r".*You are in (?:emergency|rescue) mode.*",
}
ANSWER = r"FEROX-[0-9a-f]{16}:\d+"
STAGES = r".*BdsDxe: starting .*|.*live-root \S+ \w+: .*|.*reboot: .*"
# The guest ended by itself. "guest-shutdown" may be what the test asked for, and says so then.
RESETS = ("guest-reset", "guest-panic")
QUESTION = re.compile(r"printf 'FEROX-%s:%s\\n' '([0-9a-f]{16})' \"\$\(\((\d+) \* (\d+)\)\)\"")


class Refused(Exception):
    """A rule or a file that cannot be used."""


def whole(row: object) -> bool:
    """Has it what every record has, each in its own type? Only the names may be absent, which `events` reports."""
    if not isinstance(row, dict) or type(row.get("t")) not in (int, float) or not math.isfinite(row["t"]):
        return False
    if not all(isinstance(row.get(name), str) for name in ("content", "direction")):
        return False
    row["content"].encode("utf-8", "surrogateescape")  # raises a ValueError for what no terminal can have sent
    return all(isinstance(row.get(name), str | None) for name in ("session", "console"))


def events(data: bytes) -> tuple[list[dict], list[str]]:
    """The records of a trace, and what is wrong with them. A record that is cut off is no record."""
    rows, wrong = [], []
    for number, line in enumerate(data.splitlines(keepends=True), 1):
        try:
            row = json.loads(line)
            if not whole(row):
                raise ValueError("no record")
        except (ValueError, OverflowError, RecursionError):
            wrong.append(f"record {number} is cut off or damaged")
            continue
        if not line.endswith(b"\n"):
            wrong.append(f"record {number} has no end")
        if rows and row["t"] < rows[-1]["t"]:
            wrong.append(f"record {number} is earlier than the one before it")
        rows.append(row)
    for name in ("session", "console"):
        if len({row.get(name) for row in rows}) != 1 or not rows[0].get(name):
            wrong.append(f"the records do not all name one {name}")
    return rows, wrong


def lines(rows: list[dict]) -> list[tuple[float, str, str]]:
    """The time, the kind and the text of each line, in the order in which they began. A line of the console stays whole, also
    when the test typed or noted something in the middle of it."""
    terminal, result, last = TerminalText(), [], None
    line = None  # the place of the console's unfinished line in the result
    for row in rows:
        if row["direction"] != "rx":
            result.append([row["t"], row["direction"], row["content"].strip("\r\n")])
            continue
        if last is not None and row["t"] - last >= SILENCE:
            result.append([row["t"], "silence", f"{row['t'] - last:.1f} seconds without output"])
        last = row["t"]
        for part in re.findall(r"[^\n]*\n|[^\n]+", terminal.feed(row["content"].encode("utf-8", "surrogateescape"))):
            if line is None:
                line = len(result)
                result.append([row["t"], "rx", ""])
            result[line][2] += part.rstrip("\n")
            if part.endswith("\n"):
                line = None
    return [tuple(item) for item in result]


def decides(text: str) -> str | None:
    """The name of what a line of the console decides or tells about the stages, or None."""
    return next((name for name, pattern in {**FAILURES, "answer": ANSWER, "stage": STAGES}.items() if re.fullmatch(pattern, text)), None)


def redacted(shown: list[tuple[float, str, str]], rules: list[dict]) -> tuple[list[tuple[float, str, str]], dict[str, int]]:
    """Apply reviewed rules to the view. The marks of the stages, of a failure and of the end stay as they are."""
    result, used = [], {}
    for time, kind, text in shown:
        new = text
        for rule in rules:
            if not (isinstance(rule, dict) and all(isinstance(rule.get(name), str) and rule[name] for name in ("pattern", "with", "why"))):
                raise Refused("a rule needs a pattern, a word to put there and a reason")
            new, count = re.subn(rule["pattern"], lambda _, word=rule["with"]: word, new)
            used[rule["why"]] = used.get(rule["why"], 0) + count
        if new != text and (kind in ("end", "silence") or kind == "rx" and decides(text)):
            raise Refused(f"a rule would change a line that decides, at {time:.3f} s")
        result.append((time, kind, new))
    return result, used


def unidentified(data: bytes, receipt: dict) -> list[str]:
    """What the receipt beside the trace does not say, or says of another trace."""
    subject, target, seen = (receipt.get(name) or {} for name in ("subject", "target", "observation"))
    missing = [f"the receipt has no {name}" for name, value, form in (
        ("subject digest", subject.get("sha256"), "[0-9a-f]{64}"), ("target", target.get("id"), ".+"),
        ("criterion", receipt.get("criterionId"), ".+")) if not re.fullmatch(form, str(value or ""))]
    digest = hashlib.sha256(data).hexdigest()
    return missing + ([] if digest in str(seen.get("evidencePointer")) else ["the receipt is not about this trace"])


def look(data: bytes, receipt: dict | None = None, rules: list[dict] = ()) -> tuple[dict, str]:
    """The index and the readable view of a trace."""
    rows, wrong = events(data)
    shown = lines(rows)
    questions = {nonce: str(int(a) * int(b)) for row in rows if row["direction"] == "tx"
                 for nonce, a, b in QUESTION.findall(row["content"])}
    witnesses = []
    for number, (time, kind, text) in enumerate(shown, 1):
        name = decides(text) if kind == "rx" else "ended" if kind == "end" else None
        if name == "answer":
            nonce, value = text.removeprefix("FEROX-").split(":")
            name = "answer" if questions.get(nonce) == value else None  # an echo, or an answer to nothing
        if name and name != "stage":
            witnesses.append({"line": number, "seconds": time, "what": name, "text": text})
    ends = [row["content"] for row in rows if row["direction"] == "end"]
    failures = [item for item in witnesses if item["what"] in FAILURES or item["what"] == "ended" and item["text"] in RESETS]
    answered = any(item["what"] == "answer" for item in witnesses)
    gaps = unidentified(data, receipt) if receipt is not None else []
    if not rows or any("do not all name" in problem for problem in wrong):
        gaps += ["the trace does not say which capture it is"]
    if len(ends) != 1 or rows[-1]["direction"] != "end":
        wrong.append("the capture has no end of its own")
    if ends and ends[0].startswith(CAPTURE_LOST):
        wrong.append("the capture was lost before the guest ended")
    if ends and ends[0].startswith(MACHINE_LOST):
        wrong.append("the machine was lost before the guest ended")
    if not answered:
        wrong.append("no shell answered a question of this capture")
    outcome = "blocked" if gaps else "failed" if failures else "incomplete" if wrong else "complete"
    clean, used = redacted(shown, list(rules))
    names = {"tx": "typed", "keyboard": "typed on the keyboard", "note": "note", "end": "END", "silence": "silence"}
    view = "".join(f"{time:10.3f}  {text}\n" if kind == "rx" else f"{time:10.3f}  == {names.get(kind, kind)}: {text}\n"
                   for time, kind, text in clean)
    return {
        "capture": {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "records": len(rows),
                    "session": rows[0].get("session") if rows else None, "console": rows[0].get("console") if rows else None,
                    "seconds": rows[-1]["t"] if rows else None},
        "outcome": outcome, "eligible": outcome == "complete", "end": ends[0] if len(ends) == 1 else None,
        "problems": [*gaps, *wrong], "silences": [text for _, kind, text in shown if kind == "silence"], "witnesses": witnesses,
        "redacted": used, "view": {"sha256": hashlib.sha256(view.encode("utf-8", "backslashreplace")).hexdigest(), "lines": len(clean)},
    }, view


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("transcript", type=Path)
    for name in ("--receipt", "--redact", "--view", "--index"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        receipt, rules = (path and json.loads(path.read_text(encoding="utf-8")) for path in (args.receipt, args.redact))
        index, view = look(args.transcript.read_bytes(), receipt, rules or [])
    except (Refused, OSError, ValueError, re.error) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    if args.view:
        args.view.write_text(view, encoding="utf-8", errors="backslashreplace")
    else:
        sys.stdout.write(view.encode("utf-8", "backslashreplace").decode())
    text = json.dumps(index, indent=2) + "\n"
    if args.index:
        args.index.write_text(text, encoding="utf-8")
    print(f"{index['outcome']}: {'; '.join(index['problems']) or index['end']}", file=sys.stderr)
    return 0 if index["eligible"] else 1


if __name__ == "__main__":
    sys.exit(main())
