"""VER-003: a readable view of a serial trace that keeps what decides, and how its capture ended."""
import json
import sys

import evidence

sys.path.insert(0, str(evidence.ROOT / "tests/boot"))
import trace_view  # noqa: E402

NAMES = ("bios", "uefi", "uefi-stopped", "reset", "truncated", "usable-console")
TRACES = tuple(f"tests/boot/traces/{name}.jsonl" for name in NAMES)
ticket = evidence.Ticket(
    "VER-003", "Normalized serial traces", limits=
    ("Made-up traces in the form that tests/boot/serial_vm.py writes, with escape sequences, CR LF, and a letter whose bytes came in two "
     "records. tests/boot/boot_test.py applies the same code to every real one, and passes none that is not complete.",
     "The view is for reading. Evidence is the trace itself, by its digest."))


def looked(work, name: str, **options) -> tuple[dict, str]:
    return trace_view.look((work / f"{name}.jsonl").read_bytes(), **options)


def short(index: dict) -> list:
    return [index["outcome"], index["end"], [item["what"] for item in index["witnesses"]]]


@ticket.reference(
    "Normalize a start with BIOS, one with UEFI, one whose firmware finds nothing to start, one that resets after an answer and shows its "
    "login twice, one whose last record is cut off, and a usable console.",
    expected="Each keeps its own end. Only the whole ones with an answer are eligible.", require={
        "seen": {"bios": ["complete", "stopped by the test", ["answer", "ended"]],
                 "uefi": ["complete", "stopped by the test", ["answer", "ended"]],
                 "uefi-stopped": ["failed", "stopped by the test", ["firmware-stopped", "firmware-stopped", "ended"]],
                 "reset": ["failed", "guest-reset", ["answer", "ended"]], "truncated": ["incomplete", None, []],
                 "usable-console": ["complete", "guest-shutdown", ["answer", "ended"]]},
        "eligible": ["bios", "uefi", "usable-console"], "silences": {"uefi": ["12.5 seconds without output"]},
        "wholeLetter": True, "escapes": False, "capturesUnchanged": True
    }, inputs=TRACES)
def golden_traces(work):
    before = {name: (work / f"{name}.jsonl").read_bytes() for name in NAMES}
    seen = {name: looked(work, name) for name in NAMES}
    for name, (_, view) in seen.items():
        (work / f"{name}.txt").write_text(view, encoding="utf-8")
    return {"seen": {name: short(index) for name, (index, _) in seen.items()},
            "eligible": [name for name, (index, _) in seen.items() if index["eligible"]],
            "silences": {name: index["silences"] for name, (index, _) in seen.items() if name == "uefi"},
            "wholeLetter": "Unité optique" in seen["uefi"][1], "escapes": any("\x1b" in view or "\r" in view for _, view in seen.values()),
            "capturesUnchanged": all((work / f"{name}.jsonl").read_bytes() == data for name, data in before.items()),
            "views": {name: view.splitlines() for name, (_, view) in seen.items()},
            "captures": {name: index["capture"]["sha256"] for name, (index, _) in seen.items()}}


def receipt(index: dict) -> dict:
    return {"criterionId": "SMALL/serial", "subject": {"kind": "fixture", "identity": "small.iso", "sha256": "a" * 64},
            "target": {"id": "small-machine"}, "observation": {"evidencePointer": f"transcript.jsonl sha256 {index['capture']['sha256']}"}}


@ticket.contrasting(
    "Take the digest of the subject, the target, or the check out of the receipt beside a complete trace. Give it the receipt of "
    "another trace. Take the name of the session out of the trace.", expected="Blocked, with what is missing. The trace fills no gap.",
    require={
        "whole": ["complete", []], "subject": ["blocked", ["the receipt has no subject digest"]],
        "target": ["blocked", ["the receipt has no target"]], "criterionId": ["blocked", ["the receipt has no criterion"]],
        "other": ["blocked", ["the receipt is not about this trace"]],
        "session": ["blocked", ["the trace does not say which capture it is", "the records do not all name one session"]]
    }, inputs=TRACES)
def withheld_identity(work):
    index, _ = looked(work, "bios")
    whole, other = receipt(index), receipt(looked(work, "uefi")[0])
    offered = {"whole": whole, **{name: {key: value for key, value in whole.items() if key != name}
                                  for name in ("subject", "target", "criterionId")}, "other": other}
    seen = {name: looked(work, "bios", receipt=one)[0] for name, one in offered.items()}
    rows = [json.loads(line) for line in (work / "bios.jsonl").read_text().splitlines()]
    nameless = "".join(json.dumps({key: value for key, value in row.items() if key != "session"}) + "\n" for row in rows)
    seen["session"] = trace_view.look(nameless.encode())[0]
    return {name: [one["outcome"], one["problems"]] for name, one in seen.items()}


@ticket.contrasting(
    "Redact the name of the user by a rule with a reason. Then use rules that would also change a failure of the firmware, the answer, "
    "and the end.", expected="The first one changes only the view. The others are refused, because they would hide what decides.",
    require={
        "named": False, "redacted": {"a name": 4}, "outcome": "complete", "sameCapture": True,
        "refused": {"uefi-stopped": True, "bios": True, "reset": True}
    }, inputs=TRACES)
def redaction(work):
    plain, _ = looked(work, "bios")
    index, view = looked(work, "bios", rules=[{"pattern": r"\blive\b(?=@|  ?\()", "with": "USER", "why": "a name"}])
    refused = {}
    for name, pattern in (("uefi-stopped", "failed to load"), ("bios", r":408\b"), ("reset", "guest-reset")):
        try:
            looked(work, name, rules=[{"pattern": pattern, "with": "...", "why": "tidy"}])
            refused[name] = False
        except trace_view.Refused:
            refused[name] = True
    return {"named": "live@" in view, "redacted": index["redacted"], "outcome": index["outcome"],
            "sameCapture": index["capture"] == plain["capture"], "refused": refused}


@ticket.contrasting(
    "Damage the third record of a complete trace: the time as text, as null, and as no number; the content as null, as a number, and with "
    "a character that no terminal can send; the name of the session as a list; and a list in place of the record.",
    expected="Each is a damaged record of an incomplete trace, and none ends the check itself.", require={
        "seen": {name: ["incomplete", ["record 3 is cut off or damaged"]] for name in (
            "time-text", "time-null", "time-nan", "content-null", "content-number", "content-surrogate", "session-list", "list")}
    }, inputs=TRACES)
def damaged_records(work):
    lines = (work / "bios.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    row, seen = json.loads(lines[2]), {}
    for name, record in {
        "time-text": row | {"t": "1.0"}, "time-null": row | {"t": None}, "time-nan": row | {"t": float("nan")},
        "content-null": row | {"content": None}, "content-number": row | {"content": 7}, "content-surrogate": row | {"content": "\ud800"},
        "session-list": row | {"session": [row["session"]]}, "list": [row]}.items():
        index, _ = trace_view.look("".join([*lines[:2], json.dumps(record) + "\n", *lines[3:]]).encode())
        seen[name] = [index["outcome"], index["problems"]]
    return {"seen": seen}
