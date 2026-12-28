#!/usr/bin/env python3
"""Say how far one start came, who stopped it, and what of its record may leave this computer.

    attempts.py TRANSCRIPT [--stages image|fixture]

`classify` puts the trace of serial_vm.py beside what is known without the console: was the machine started, and did the guest
still run when the capture ended? It gives one outcome:

    usable-shell   every stage was confirmed, up to the fresh answer of a shell
    guest-failed   the guest said that it failed, or it ended by itself before it answered
    unverified     nothing failed, and a stage was not confirmed: the time was over, the harness stopped, or the capture was lost
    not-started    no guest ran, so there is no verdict about one

The last confirmed stage is the last one without a gap before it. The stage after it is unknown, also when a later one was seen.
`sample` keeps a bounded part of the console, and `redacted` takes personal values out of it. `ledger` pairs each fault with the
healthy start that followed it.
"""
from collections.abc import Iterable, Mapping
from pathlib import Path
import argparse
import json
import re
import sys

sys.dont_write_bytecode = True

import trace_view

NOTE, FIRMWARE = "checkpoint: ", "firmware says: "  # what a test notes in a trace
# Each stage with the console line that confirms it. boot_test.py notes the firmware's route, which SeaBIOS tells only its debug port.
IMAGE = {
    "launch": None,  # confirmed by the machine and not by the console
    "firmware-route": r'.*BdsDxe: starting .*',
    "loader": r".*(?:ISOLINUX|SYSLINUX) \d.*|.*(?:Welcome to|GNU) GRUB\b.*|.*EFI stub: .*",
    "kernel": r".*\[ *\d+\.\d{6}\].*",  # any line with the kernel's time; an ordinary start of the image shows none
    "early-userspace": r".*Run /init as init process.*|.*live-root \S+ entry: .*",
    "live-medium": r".*live-root \S+ medium: opened .*",
    "live-root": r".*live-root \S+ root: changes go to .*",
    "root-transfer": r".*live-root \S+ handover: .*",
    "target-init": r".*live-root \S+ started.*|.*Welcome to (?!GRUB)(?!.*initramfs).+!.*",
    "shell-prompt": r"\[[a-z]+@ferox [^\]]*\][#$] .*",
    "answer": None,  # confirmed by trace_view, which knows the question
}
# A stage that says nothing on many machines, and the later one that cannot be reached without it.
IMPLIED = {"kernel": "early-userspace", "loader": "kernel"}
STAGES = {"image": IMAGE, "fixture": {name: IMAGE[name] for name in (
    "launch", "firmware-route", "loader", "kernel", "early-userspace", "target-init", "shell-prompt", "answer")}}
STOP = re.compile(r".*live-root \S+ STOP at ([\w-]+): .*")
# The stage that a stop of the live root belongs to. Its own names are finer.
STOPS = {"options": "live-medium", "medium": "live-medium", "payload": "live-root", "contents": "live-root", "format": "live-root",
         "root": "live-root", "init": "root-transfer", "handover": "root-transfer"}
SELF_ENDED = ("guest-reset", "guest-panic", "guest-shutdown")
CAPTURE_LOST = "capture lost"
BUDGET = {"first": 40, "last": 40, "bytes": 16384}  # what a sample keeps: lines of each end, and characters of all of them
STAMP = re.compile(r"^\[ *\d+\.\d+\](?:\[ *\w+\])? ")


class Refused(Exception):
    """An export that would change what is said about the start, or still has a value that has to go."""


def classify(data: bytes | None, stages: str = "image", *, prelaunch: Mapping | None = None, interrupted: str | None = None) -> dict:
    """One outcome with every stage accounted for.

    `prelaunch` has the "cause" and "reason" for which nothing was started. `interrupted` says why the harness stopped the observation.
    """
    wanted = STAGES[stages]
    if prelaunch or data is None:
        cause = dict(prelaunch or {"cause": "infrastructure", "reason": "there is no trace of a start"})
        return {"outcome": "not-started", **cause, "lastConfirmed": None, "nextUnknown": next(iter(wanted)), "failure": None,
                "stages": [{"stage": name, "state": "not reached"} for name in wanted]}
    rows, _ = trace_view.events(data)
    index, _ = trace_view.look(data)  # what decides, and how the capture ended
    seen, noted, told = {"launch": (0, 0.0)} if rows else {}, set(), []  # the line and the second of each stage
    for line, (time, kind, text) in enumerate(trace_view.lines(rows), 1):
        if kind == "note" and text.startswith(NOTE):
            name = {"live-userspace": "target-init", "challenge-response": "answer"}.get(text.removeprefix(NOTE), text.removeprefix(NOTE))
            if name in wanted and name != "answer":
                seen.setdefault(name, (line, time))
                noted.add(name)  # a test can write down later what it saw earlier
        elif kind == "note" and text.startswith(FIRMWARE):
            told.append({"line": line, "seconds": time, "what": "firmware-stopped", "text": text})
        elif kind == "rx":
            for name, pattern in wanted.items():
                if pattern and re.fullmatch(pattern, text):
                    seen.setdefault(name, (line, time))
    if answer := next((item for item in index["witnesses"] if item["what"] == "answer"), None):
        seen["answer"] = answer["line"], answer["seconds"]
    names = list(wanted)
    failure = next(({"stage": None, **item} for item in (*index["witnesses"], *told) if item["what"] in trace_view.FAILURES), None)
    end = index["end"]
    if failure is None and end in SELF_ENDED and "answer" not in seen:
        failure = {"stage": None, "line": index["view"]["lines"], "seconds": index["capture"]["seconds"], "what": "ended", "text": end}
    if failure:  # what the machine tried afterwards is no progress of this start
        seen = {name: place for name, place in seen.items() if name in noted or place[0] <= failure["line"]}
    implied = {}
    for name, later in IMPLIED.items():
        if later in seen and name not in seen:
            seen[name], implied[name] = seen[later], later
    gap = next((number for number, name in enumerate(names) if name not in seen), len(names))
    if failure:
        stopped = STOP.fullmatch(failure["text"])
        # A stop names its stage. Any other failure happened after the last thing that was confirmed before it.
        before = [number for number, name in enumerate(names) if name in seen]
        failure["stage"] = STOPS.get(stopped[1], "early-userspace") if stopped else names[min(max(before, default=-1) + 1, len(names) - 1)]
    lost = str(end or "").startswith(CAPTURE_LOST) or not end
    if failure:
        outcome, cause, reason = "guest-failed", "guest", failure["text"]
    elif lost:
        outcome, cause, reason = "unverified", "capture", end or "the trace has no end, so the capture was cut off"
    elif interrupted:
        outcome, cause, reason = "unverified", "harness", interrupted
    elif gap == len(names):
        outcome, cause, reason = "usable-shell", None, None
    else:
        outcome, cause, reason = "unverified", "observation", f"{names[gap]} was not confirmed"
    return {
        "outcome": outcome, "cause": cause, "reason": reason, "lastConfirmed": names[gap - 1] if gap else None,
        "nextUnknown": names[gap] if gap < len(names) else None, "failure": failure, "stages": [
            {"stage": name, "state": "confirmed" if number < gap else "unknown" if number == gap else "seen after a gap" if name in seen
             else "not reached"} | ({"seconds": seen[name][1]} if name in seen else {})
            | ({"by": implied[name]} if name in implied else {}) for number, name in enumerate(names)],
    }


def sample(data: bytes, stages: str = "image", budget: Mapping[str, int] = BUDGET) -> dict:
    """The start and the end of the console, and between them the first failure. What was left out is counted.

    A line that repeats the one before it, apart from the kernel's time, is counted and not repeated. The whole trace stays as it is.
    """
    index, _ = trace_view.look(data)
    kept: list[dict] = []
    for time, kind, text in trace_view.lines(trace_view.events(data)[0]):
        if kind == "rx" and not text.strip():
            continue
        if kept and kind == kept[-1]["kind"] and STAMP.sub("", text) == STAMP.sub("", kept[-1]["text"]):
            kept[-1]["times"] += 1
            continue
        kept.append({"seconds": time, "kind": kind, "text": text, "times": 1})
    failure = next((item for item in index["witnesses"] if item["what"] in trace_view.FAILURES), None)
    chosen, size = {}, 0
    first = next((number for number, row in enumerate(kept) if failure and row["text"] == failure["text"]), None)
    ends = [number for pair in zip(range(budget["first"]), range(len(kept) - 1, len(kept) - 1 - budget["last"], -1)) for number in pair]
    for number in (*([] if first is None else [first]), len(kept) - 1, *ends):  # the failure and the end come before the rest
        if 0 <= number < len(kept) and number not in chosen:
            row = dict(kept[number])
            room = budget["bytes"] - size
            if len(row["text"]) > room:
                if number not in (first, len(kept) - 1) or room < 1:
                    continue
                row["text"], row["cutTo"] = row["text"][:room], room
            chosen[number] = row
            size += len(row["text"])
    records = sum(row["times"] for row in kept)
    return {
        "capture": index["capture"] | {"end": index["end"]}, "budget": dict(budget),
        "lines": [{"line": number + 1, **chosen[number]} for number in sorted(chosen)],
        "omitted": {"lines": len(kept) - len(chosen), "repetitions": records - len(kept),
                    "characters": sum(len(row["text"]) for row in kept) - size},
        "firstFailure": failure and {"line": None if first is None else first + 1, "what": failure["what"], "text": failure["text"]},
    }


PLACES = (  # directories that have a person's or a builder's name in them
    (re.compile(r"/(?:home|Users)/(?!live\b)[^/\s\"':,;]+(?:/[^\s\"':,;]*)?"), "<home>"),
    (re.compile(r"(?:/__w|/github/(?:workspace|home)|/runner/_work)(?:/[^\s\"':,;]*)?"), "<workspace>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<address>"),
)


def redacted(value, private: Iterable[str] = ()):
    """A copy without the given values and without places that name a person. Digests stay, because no rule touches one."""
    names = sorted({name for name in private if name and name not in ("/", ".")}, key=len, reverse=True)
    counted = 0

    def clean(text: str) -> str:
        nonlocal counted
        for name in names:
            # A short name must be a word of its own, or it would eat parts of other words.
            pattern = re.escape(name) if "/" in name else rf"(?<![\w-]){re.escape(name)}(?![\w-])"
            text, count = re.subn(pattern, "<private>", text)
            counted += count
        for pattern, word in PLACES:
            text, count = pattern.subn(word, text)
            counted += count
        return text

    def walk(item):
        if isinstance(item, str):
            return clean(item)
        if isinstance(item, Mapping):
            return {key: walk(part) for key, part in item.items()}
        return [walk(part) for part in item] if isinstance(item, list | tuple) else item

    return walk(value), counted


def export(data: bytes, stages: str = "image", private: Iterable[str] = (), budget: Mapping[str, int] = BUDGET, **known) -> dict:
    """What a log may show of a start: its classification and a sample, without private values.

    The words that decide have to be the same afterwards, or nothing is exported.
    """
    whole = {"classification": classify(data, stages, **known), "sample": sample(data, stages, budget)}
    result, count = redacted(whole, private)
    for name in ("outcome", "cause", "lastConfirmed", "nextUnknown"):
        if result["classification"][name] != whole["classification"][name]:
            raise Refused(f"a private value is part of {name}")
    if (failure := whole["classification"]["failure"]) and [
            result["classification"]["failure"][name] for name in ("stage", "what")] != [failure[name] for name in ("stage", "what")]:
        raise Refused("a private value is part of the failure's name")
    return result | {"redactions": count}


def pair(original: str, fault: Mapping, control: Mapping | None) -> dict:
    """One line of the ledger. A fault counts only when the unchanged image started again afterwards.

    `fault` has the "change", the digest of the copy and its classification or media check; `control` the digest and the
    outcome of the start that followed.
    """
    healthy = bool(control and control["sha256"] == original and control["outcome"] == "usable-shell")
    isolated = isinstance(fault.get("change"), str) and fault["sha256"] != original
    problems = ([] if isolated else ["the fault does not name one change of a copy"]) + (
        [] if healthy else ["no healthy start of the original followed"])
    return {"original": original, "change": fault.get("change"), "changed": fault["sha256"], "observed": fault["observed"],
            "control": dict(control) if control else None, "attribution": "inconclusive" if problems else "the change", "problems": problems}


def ledger(original: str, pairs: Iterable[tuple[Mapping, Mapping | None]]) -> dict:
    rows = [pair(original, *item) for item in pairs]
    return {"original": original, "pairs": rows, "conclusive": all(row["attribution"] == "the change" for row in rows)}



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("transcript", type=Path)
    parser.add_argument("--stages", choices=STAGES, default="image")
    args = parser.parse_args()
    print(json.dumps(export(args.transcript.read_bytes(), args.stages), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
