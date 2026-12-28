"""What a start may count as: an independent cold start, a row of a transport, an ordinary UEFI run. Nothing is started here.

A run is described by what the test machine did and what the guest said:

    {"command": [...], "classification": attempts.classify(...), "session": ..., "bootId": ..., "machineId": ..., "answer": ...,
     "variables": {"before": digest, "template": digest}}        variables only with UEFI
"""
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
import json
import re

import launch_plan
from launch_plan import Diagnostic

ROOT = Path(__file__).resolve().parents[2]
# QEMU options that give a guest the state of an earlier one.
RESUMES = ("-incoming", "-loadvm")
# What every start through a firmware shows, before a shell can answer.
COLD = ("firmware-route", "early-userspace", "live-medium", "live-root", "root-transfer", "target-init", "shell-prompt", "answer")
ROUTES = {"optical": "optical", "removable": "usb"}  # a transport of image/boot-routes.json, and the word for it in a target's id


def problem(code: str, path: str, message: str) -> Diagnostic:
    return Diagnostic(code, path, message)


def fresh_store(before: str, template: str) -> list[Diagnostic]:
    """May this variable store show that a firmware finds a medium by itself? Only an unused copy of the template may."""
    return [] if before == template else [
        problem("used-variables", "/variables", "the store is no fresh copy of the template, so it may hold an entry of an earlier start")]


def cold(run: Mapping) -> list[Diagnostic]:
    """What speaks against a start from the firmware on, with nothing of an earlier guest."""
    found = [problem("resumed-guest", "/command", f"{word} gives the guest an earlier state") for word in RESUMES if word in run["command"]]
    seen = {row["stage"] for row in run["classification"]["stages"] if row["state"] in ("confirmed", "seen after a gap")}
    if missing := [stage for stage in COLD if stage not in seen]:
        found.append(problem("no-cold-start", "/stages", f"the console did not show {', '.join(missing)}"))
    if "variables" in run:
        found += fresh_store(**run["variables"])
    return found


def independent(first: Mapping, second: Mapping) -> list[Diagnostic]:
    """What speaks against two starts that owe nothing to each other."""
    found = [*cold(first), *cold(second)]
    for name, what in (("session", "the console session"), ("bootId", "the kernel's boot ID"), ("machineId", "the machine ID"),
                       ("answer", "the answer of the shell")):
        if first[name] == second[name]:
            found.append(problem("same-state", f"/{name}", f"{what} is the same in both"))
    return found


def transports(receipts: Iterable[Mapping], image: str, firmware: str) -> dict[str, dict]:
    """The verdict of each transport that the image is made for, from the shell receipts about it. One is no evidence for another."""
    policy = json.loads((ROOT / "image/boot-routes.json").read_text(encoding="utf-8"))["transports"]
    rows = {}
    for name in (name for name, entry in policy.items() if entry["status"] == "included"):
        fitting = [receipt for receipt in receipts if receipt["subject"].get("sha256") == image
                   and re.fullmatch(rf"x86[-_]64-qemu-{firmware}-(?:kvm|tcg)-{ROUTES[name]}", receipt["target"]["id"])]
        verdicts = {receipt["observation"]["verdict"] for receipt in fitting}
        rows[name] = {"verdict": "Not run" if not verdicts else "Fail" if "Fail" in verdicts else "Pass" if verdicts == {"Pass"} else "Not run",
                      "receipts": sorted(receipt["criterionId"] for receipt in fitting)}
    return rows


def uefi_scope(firmware_files: Mapping[str, str], secure_boot: int | None, setup_mode: int | None) -> dict:
    """What an ordinary UEFI run has verified, from the policy, the firmware's files and the guest's own variables."""
    rows = {row["id"]: row for row in json.loads(launch_plan.POLICY.read_text(encoding="utf-8"))["rows"]}
    register = json.loads((ROOT / "tests/boot/fixtures.json").read_text(encoding="utf-8"))["fixtures"]
    known = {digest: name for name, row in register.items() for digest in row["files"].values()}
    return {
        "row": "x86_64-uefi", "policy": rows["x86_64-uefi"]["decision"]["status"], "secureBootRow": rows["x86_64-uefi-secure-boot"]["decision"]["status"],
        "firmware": {Path(path).name: known.get(f"sha256:{digest}") for path, digest in firmware_files.items()},
        "secureBoot": {0: "off", 1: "on"}.get(secure_boot, "unknown"), "setupMode": setup_mode, "verified": ["ordinary UEFI start"],
        "notVerified": ["Secure Boot", "a signed chain", "a saved boot entry", "physical firmware"]}


def claim(scope: Mapping, receipt: Mapping, words: str) -> list[Diagnostic]:
    """May a receipt of this scope be called that? The receipt stays as it is either way."""
    asks_signature = re.search(r"\b(?:signed|signature|secure[- ]boot|trusted|verified boot)\b", words, re.IGNORECASE)
    if asks_signature and scope["secureBoot"] != "on":
        return [problem("unsupported-claim", "/claim", f"{receipt['criterionId']} is of a run with Secure Boot {scope['secureBoot']}, so no signature was checked")]
    if asks_signature and scope["secureBootRow"] != "included":
        return [problem("unsupported-claim", "/claim", "Secure Boot is no included target of this image")]
    return []


def until(data: bytes, last: str) -> bytes:
    """The records of a transcript up to the line of the console that has `last`, with an end of its own."""
    rows, seen = [], ""
    for row in map(json.loads, data.splitlines()):
        if row["direction"] == "end":
            break
        if row["direction"] == "rx":
            seen += row["content"]
            if (place := seen.find(last)) >= 0 and (stop := seen.find("\n", place)) >= 0:
                kept = len(row["content"]) - (len(seen) - stop - 1)
                rows.append({**row, "content": row["content"][:kept]})
                break
        rows.append(row)
    else:
        raise ValueError(f"the console never showed {last!r}")
    if not rows or last not in seen:
        raise ValueError(f"the console never showed {last!r}")
    rows.append({**rows[-1], "direction": "end", "content": "cut off by the test"})
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def in_order(times: Sequence[float | None]) -> bool:
    return None not in times and list(times) == sorted(times)
