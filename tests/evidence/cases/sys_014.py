"""SYS-014: a loader failure, an early mount failure, a root that is not found and a silent console are four results."""
import json

import evidence
from harness_fixture import CONSOLE, LIVE

import boot_diagnostic  # harness_fixture has made it available

ticket = evidence.Ticket(
    "SYS-014", "Boot diagnostic",
    limits=("The transcripts are made up. The guest test live_system_test.py makes such records of real starts.",),
    configuration="tests/boot/boot_diagnostic.py on made-up console transcripts; no virtual machine or hardware")
SCHEMA = "schemas/boot-diagnostic.schema.json"
READER = ("tests/boot/attempts.py", "tests/boot/trace_view.py", SCHEMA)
ARTIFACT = {"name": "stand-in.iso", "sha256": "5" * 64}
FIRMWARE = ("note", "checkpoint: firmware-route")
# Dummy values that stand for a person, a computer and a secret. None may be in a record.
PERSON, HOST, SECRET, ADDRESS = "dummy-person", "dummy-host", "dummy-hunter2", "52:54:00:12:34:56"
PLACE = f"/srv/{HOST}/builds/stand-in.iso"
MARKS = (PERSON, HOST, SECRET, ADDRESS, PLACE)
NOISE = (f"building {PLACE} for {PERSON}@example.invalid", f"wifi password={SECRET} on {ADDRESS}", f"home /home/{PERSON}/keys on {HOST}")
LOADER = CONSOLE[0]
SILENT = "stopped by the test"


def transcript(*lines, end=SILENT) -> bytes:
    rows = [line if isinstance(line, tuple) else ("rx", line + "\r\n") for line in lines] + [("end", end)]
    return b"".join(json.dumps({"t": float(number), "session": "a", "console": "ttyS0", "direction": kind, "content": text}).encode() + b"\n"
                    for number, (kind, text) in enumerate(rows, 1))


FAILED = {  # each with the noise before its last words
    "loader": transcript(FIRMWARE, LOADER, *NOISE, f"Could not find kernel image: linux from {PLACE}", "boot: "),
    "early mount": transcript(FIRMWARE, *CONSOLE[:3], *NOISE, f"{LIVE} STOP at mounts: missing-mount: nothing is mounted at /sys, says {HOST}", "sh-5.3# "),
    "root selection": transcript(FIRMWARE, *CONSOLE[:3], *NOISE, f"{LIVE} STOP at medium: no-medium: no drive holds the medium of {PERSON}", "sh-5.3# "),
    "console": transcript(FIRMWARE, *CONSOLE, *NOISE)}


def read(data: bytes, **known) -> dict:
    return boot_diagnostic.diagnose(data, artifact=ARTIFACT, target="synthetic", source="f" * 40, private=MARKS[:2] + (PLACE,), **known)


def short(record: dict) -> list:
    return [record["classification"], record["lastVerifiedStage"], record["nextStage"], record["failure"] and record["failure"]["stage"]]


@ticket.reference("Read a start that ends with an answer of its shell, and one record of each kind of failure without private values.",
                  expected="Each record names the artifact, the last verified stage and one kind of failure.",
                  require={"records": {
                      "loader": ["loader-failed", "loader", "kernel", "loader"],
                      "early mount": ["early-mount-failed", "early-userspace", "live-medium", "early-userspace"],
                      "root selection": ["root-selection-failed", "early-userspace", "live-medium", "live-medium"],
                      "console": ["console-timeout", "target-init", "shell-prompt", None]},
                      "distinct": 4, "artifacts": [ARTIFACT], "words": True},
                  inputs=READER)
def four_outcomes(work):
    records = {name: read(data) for name, data in FAILED.items()}
    words = json.loads((work / "boot-diagnostic.schema.json").read_text(encoding="utf-8"))["properties"]["classification"]["enum"]
    return {"records": {name: short(record) for name, record in records.items()},
            "distinct": len({record["classification"] for record in records.values()}),
            "artifacts": [json.loads(text) for text in {json.dumps(record["artifact"]) for record in records.values()}],
            "words": {record["classification"] for record in records.values()} <= set(words),
            "failures": {name: record["failure"] for name, record in records.items()}}


@ticket.contrasting("Look for the dummy person, computer, password, hardware address and path in the records of all four.",
                    expected="The excerpts still show the stage, and hold none of the values.",
                    require={"found": {}, "wereInTheTranscripts": True, "redacted": True, "stageShown": True, "bounded": True}, inputs=READER)
def private_values(work):
    records = {name: read(data) for name, data in FAILED.items()}
    texts = {name: json.dumps(record) for name, record in records.items()}
    return {"found": {name: found for name, text in texts.items() if (found := [mark for mark in MARKS if mark in text])},
            "wereInTheTranscripts": all(mark.encode() in data for data in FAILED.values() for mark in MARKS),
            "redacted": all(record["redactions"] >= len(NOISE) for record in records.values()),
            "stageShown": all(record["failure"]["text"] == record["excerpt"][-1]["text"] for record in records.values() if record["failure"]),
            "bounded": all(len(record["excerpt"]) <= 12 for record in records.values()),
            "excerpt": [row["text"] for row in records["early mount"]["excerpt"]]}


@ticket.contrasting("Cut the start off at each line of its console, and lose the capture of one.",
                    expected="No record names a stage that the console did not show, and a lost capture is no failure of the guest.",
                    require={"last": ["loader", "kernel", "early-userspace", "live-medium", "live-root", "root-transfer", "target-init", "target-init",
                                      "target-init"],
                             "kinds": ["stage-timeout"] * 6 + ["console-timeout"] * 3,
                             "lost": ["observation-lost", "target-init", "shell-prompt", None]}, inputs=READER)
def no_invented_stage(work):
    cut = [read(transcript(FIRMWARE, *CONSOLE[:number])) for number in range(1, len(CONSOLE) + 1)]
    return {"last": [record["lastVerifiedStage"] for record in cut], "kinds": [record["classification"] for record in cut],
            "lost": short(read(transcript(FIRMWARE, *CONSOLE, end="capture lost before the end of the guest: test")))}
