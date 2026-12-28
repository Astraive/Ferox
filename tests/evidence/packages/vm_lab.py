"""Work package vm-lab-and-failure-classes: how a test machine is planned and watched, and who is to blame when a start stops.

The boot test, the launch plan, the classifier and the media check are the real ones. QEMU is a stand-in that plays a console, and
the ISO is a small one with stand-in programs. tests/boot/media_fault_test.py makes the same observations on real machines.
"""
import json
import lzma
from pathlib import Path
from unittest import mock

import evidence
from harness_fixture import CONSOLE, HEALTHY, LIVE, Run, serial_vm

import attempts
import launch_plan
import media_check
import media_fault_test

ISO = "tests/evidence/fixtures/vm-lab/small.iso.xz"
POLICY = "image/targets.json"
HARNESS = tuple(f"tests/boot/{name}" for name in ("serial_vm.py", "boot_test.py", "trace_view.py"))
CONFIGURATION = "The boot harness with a stand-in for QEMU and a small ISO of stand-in programs; no virtual machine or hardware"
GUEST = "QEMU is a stand-in that plays recorded lines, so this is a synthetic replay and no boot."
MEDIUM = "The small ISO has the layout of the real one, and its programs are stand-ins. The guest test repeats this on the real ISO."
STAGES = list(attempts.IMAGE)


def ticket(number: int, deliverable: str, *limits: str) -> evidence.Ticket:
    return evidence.Ticket(f"OSB-{number}", deliverable, limits=limits or (GUEST,), configuration=CONFIGURATION)


def medium(work: Path) -> Path:
    """The small ISO, unpacked. The case removes it, so that only its digest is in the record."""
    path = work / "small.iso"
    path.write_bytes(lzma.decompress((work / "small.iso.xz").read_bytes()))
    return path


def run(work: Path, *arguments, **options) -> Run:
    iso = medium(work)
    try:
        return Run(iso, *arguments, **options)
    finally:
        iso.unlink()


def sidecar(work: Path, iso: Path) -> Path:
    """The part of a build receipt that says which ISO it is about."""
    path = work / "build-receipt.json"
    path.write_text(evidence.spell({"kind": "ferox-image-build", "build": {"id": "7" * 32}, "source": {"revision": "f" * 40},
                                    "image": {"sha256": media_check.digest(iso), "sizeBytes": iso.stat().st_size}}))
    return path


def trace(*lines: str, typed: tuple = (), end: str | None = "stopped by the test") -> bytes:
    """A console record with one second between its lines."""
    rows = [("rx", line + "\r\n") for line in lines] + list(typed) + ([("end", end)] if end else [])
    return b"".join(json.dumps({"t": float(number), "session": "a", "console": "ttyS0", "direction": kind, "content": text}).encode() + b"\n"
                    for number, (kind, text) in enumerate(rows, 1))


QUESTION = (("note", "checkpoint: firmware-route"), ("rx", "[live@ferox ~]$ "),
            ("tx", "printf 'FEROX-%s:%s\\n' '0123456789abcdef' \"$((12 * 34))\"\r"), ("rx", "\r\nFEROX-0123456789abcdef:408\r\n"))


def states(found: dict) -> dict[str, str]:
    return {row["stage"]: row["state"] for row in found["stages"]}


# OSB-257 to OSB-264: the laboratory.

plan = ticket(257, "Lab planning receipt")


@plan.reference("Plan a machine for BIOS and for UEFI from the image's table of targets, and start one.",
                expected="The effective values are recorded beside the request.",
                require={"effective": {"bios": ["x86_64", "bios", "pc", "optical"], "uefi": ["x86_64", "uefi", "q35", "optical"]},
                         "architectureAsAsked": "amd64", "startedMachine": "pc-stand-in"}, inputs=(POLICY, ISO))
def approved_row(work):
    plans = {firmware: launch_plan.plan(launch_plan.Request(firmware, "kvm", "optical", architecture="amd64"), (work / "targets.json").read_bytes())
             for firmware in ("bios", "uefi")}
    return {"plans": plans, "effective": {name: [row["effective"][key] for key in ("architecture", "firmware", "machine", "source")]
                                          for name, row in plans.items()},
            "architectureAsAsked": plans["bios"]["requested"]["architecture"],
            "startedMachine": run(work).facts["vm"]["machine"]}


@plan.contrasting("Ask for a machine, an architecture and a firmware that the row does not have.",
                  expected="The plan is refused before the ISO is read.",
                  require={"verdict": "Not run", "machinesStarted": 0, "cause": "plan", "isoRead": False,
                           "refused": {"machine": "unapproved-machine", "architecture": "unknown-architecture", "firmware": "out-of-scope"}},
                  inputs=(POLICY, ISO))
def outside_the_row(work):
    policy = (work / "targets.json").read_bytes()
    refused = {name: evidence.refusals(lambda request=request: launch_plan.plan(request, policy))[0]["code"] for name, request in {
        "machine": launch_plan.Request("bios", "kvm", "optical", machine="microvm"),
        "architecture": launch_plan.Request("bios", "kvm", "optical", architecture="riscv64"),
        "firmware": launch_plan.Request("uefi-secure-boot", "kvm", "optical")}.items()}
    result = run(work, HEALTHY, "--machine", "microvm")
    return {**result.short(), "isoRead": result.facts["subjectSha256"] is not None, "refused": refused}


offline = ticket(258, "Offline launch preflight")
CARD = ("-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0")


@offline.reference("Read the command line of a planned machine, and the devices that the paused machine reports.",
                   expected="The boundary of this run: no network option and no network card.",
                   require={"planned": {"network": [], "offline": True}, "reported": [], "verdict": "Pass"}, inputs=(ISO,))
def no_card(work):
    result = run(work)
    preflight, launch = result.lifecycle[:2]
    return {"planned": {name: preflight[name] for name in ("network", "offline")}, "reported": launch["networkCards"], "verdict": result.verdict}


@offline.contrasting("Add a network card to the command line, and let another machine report a card that nobody asked for.",
                     expected="Neither can be evidence of a start without a network.",
                     require={"planned": ["network-attached", "network-attached"], "verdict": "Not run", "outcome": "not-started"}, inputs=(ISO,))
def attached_card(work):
    refused = evidence.refusals(lambda: launch_plan.inspect(["qemu", "-nic", "none", *CARD]))
    result = run(work, {**HEALTHY, "cards": 1})
    return {"planned": [row["code"] for row in refused], "subjects": [row["subject"] for row in refused], **result.short(),
            "reason": result.receipt["observation"]["rationale"]}


devices = ticket(259, "Guest device allowlist")


@devices.reference("Read the storage of a UEFI machine with the ISO, a fresh variable store and one empty disk.",
                   expected="Each device has a declared role and a lifetime. Only the disk of the test and the copied store can be written.",
                   require={"roles": {"pflash0": "firmware", "pflash1": "variable store", "cd0": "candidate", "disk0": "test disk"},
                            "written": ["pflash1", "disk0"]}, inputs=(ISO,))
def declared_devices(work):
    disk = work / "scratch.img"
    disk.write_bytes(bytes(512))
    found = launch_plan.inspect([
        "qemu", "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd", "-drive", "if=pflash,unit=1,format=raw,file=vars.fd",
        "-drive", "if=none,id=cd0,media=cdrom,readonly=on,format=raw,file=small.iso", "-drive", f"if=none,id=disk0,format=raw,file={disk}",
        "-nic", "none"], ["disk0"])
    return {"storage": found["storage"], "roles": {row["id"]: row["role"] for row in found["storage"]},
            "written": [row["id"] for row in found["storage"] if row["writes"] == "kept"]}


@devices.contrasting("Add a second writable disk without a role, name a device of this computer as the test's disk, use an option without a name, "
                     "let the guest write to the candidate, and add devices that no test has.",
                     expected="Each is refused, and nothing is attached.",
                     require={"noRole": ["unknown-device"], "device": ["unfit-target"], "option": ["unknown-device"],
                              "candidate": ["writable-original"], "hostDevices": ["unknown-device"] * 3}, inputs=(ISO,))
def undeclared_devices(work):
    def codes(*command, disks=()):
        return [row["code"] for row in evidence.refusals(lambda: launch_plan.inspect(["qemu", *command, "-nic", "none"], disks))]
    return {"noRole": codes("-drive", "if=none,id=extra,format=raw,file=extra.img"),
            "device": codes("-drive", "if=none,id=disk0,format=raw,file=/dev/null", disks=["disk0"]), "option": codes("-hda", "extra.img"),
            "candidate": codes("-drive", "if=none,id=cd0,format=raw,file=small.iso"),
            "hostDevices": codes("-device", "igb", "-device", "vfio-pci,host=01:00.0", "-device", "usb-host,vendorid=1")}


mode = ticket(260, "Execution mode observation")


@mode.reference("Start a machine for which acceleration was asked, or not, and ask QEMU which mode it runs in.",
                expected="The receipt has the reported mode beside the requested one.",
                require={"reported": "tcg", "receipt": "accelerator tcg (requested tcg)"}, inputs=(ISO,))
def reported_mode(work):
    result = run(work)
    text = result.receipt["target"]["configuration"]
    return {"reported": result.facts["vm"]["accelerator"], "queryKvm": result.facts["vm"]["queryKvm"],
            "receipt": next(part for part in text.split(", ") if part.startswith("accelerator"))}


@mode.contrasting("Let QEMU report another mode than the one that was asked for, and take acceleration away.",
                  expected="No accelerated result: the first machine never runs a guest, and the second is not started.",
                  require={"other": ["Not run", "not-started", "asked for tcg, QEMU reports {'enabled': True, 'present': True}"], "guestRan": False,
                           "without": ["Not run", 0, "infrastructure"]}, inputs=(ISO,))
def no_acceleration(work):
    other = run(work, {**HEALTHY, "accelerator": "kvm"})
    with mock.patch.object(serial_vm.os, "access", return_value=False):
        without = run(work, accel="kvm")
    return {"other": [other.verdict, other.classification["outcome"], other.receipt["observation"]["rationale"]], "guestRan": "challenge" in other.facts,
            "without": [without.verdict, without.started, without.classification["cause"]]}


cutoff = ticket(261, "Cutoff behavior trace")


@cutoff.reference("Play a start that goes on to its shell, with a budget of 60 seconds.", expected="Each checkpoint and the completion.",
                  require={"checkpoints": ["firmware-route", "live-userspace", "shell-prompt", "challenge-response"], "budget": 60, "verdict": "Pass",
                           "outcome": "usable-shell"}, inputs=(ISO,))
def advancing(work):
    result = run(work, HEALTHY, "--total-timeout", "60")
    return {"checkpoints": [row["stage"] for row in result.facts["checkpoints"]], "budget": result.facts["budgetSeconds"]["total"], **result.short()}


@cutoff.contrasting("Play a start that falls silent after the medium was opened, with a budget of 3 seconds.",
                    expected="The last checkpoint and an explicit cutoff, and no Pass.",
                    require={"checkpoints": ["firmware-route"], "verdict": "Fail", "lastConfirmed": "live-medium", "nextUnknown": "live-root",
                             "cutoff": "total cutoff 3 s"}, inputs=(ISO,))
def stalled(work):
    result = run(work, {**HEALTHY, "console": CONSOLE[:4], "shell": False}, "--total-timeout", "3")
    reason = result.receipt["observation"]["rationale"]
    return {"checkpoints": [row["stage"] for row in result.facts["checkpoints"]], **result.short(),
            "cutoff": next((part for part in reason.split(", ") if "cutoff" in part), None)}


challenge = ticket(262, "Challenge correlation receipt")


@challenge.reference("Ask the shell of two starts a fresh question each.",
                     expected="Each answer is the computed one, and belongs to the session and the question of its own start.",
                     require={"verdicts": ["Pass", "Pass"], "different": True, "ownSession": [True, True], "computed": [True, True]}, inputs=(ISO,))
def two_questions(work):
    runs = [run(work), run(work)]
    asked = [result.facts["challenge"] for result in runs]
    rows = [[json.loads(line) for line in result.trace.splitlines()] for result in runs]
    return {"verdicts": [result.verdict for result in runs], "different": asked[0]["nonce"] != asked[1]["nonce"],
            "ownSession": [{row["session"] for row in lines} == {result.facts["session"]} for lines, result in zip(rows, runs)],
            "computed": [one["expected"] in "".join(row["content"] for row in lines if row["direction"] == "rx") for one, lines in zip(asked, rows)]}


@challenge.contrasting("Play the console of an earlier start, with its question and its answer, to a new one.",
                       expected="The old answer does not fit the new question.",
                       require={"verdict": "Fail", "outcome": "unverified", "lastConfirmed": "shell-prompt", "nextUnknown": "answer"}, inputs=(ISO,))
def old_session(work):
    old = ("[live@ferox ~]$ printf 'FEROX-%s:%s\\n' '0123456789abcdef' \"$((12 * 34))\"", "FEROX-0123456789abcdef:408", "[live@ferox ~]$ ")
    return run(work, {**HEALTHY, "console": (*CONSOLE, *old), "shell": False}, "--total-timeout", "5").short()


attached = ticket(263, "Media preflight trace", MEDIUM, GUEST)


@attached.reference("Compare the ISO with its build receipt, start it, and ask the machine which file it opened.",
                    expected="One exact candidate, read-only.",
                    require={"verdict": "Pass", "same": True, "opened": [{"device": "cd0", "file": "small.iso", "readOnly": True}]}, inputs=(ISO,))
def the_candidate(work):
    iso = medium(work)
    try:
        receipt = sidecar(work, iso)
        result = Run(iso, HEALTHY, "--build-receipt", str(receipt))
    finally:
        iso.unlink()
    wanted = evidence.parse_json(receipt.read_bytes())["image"]["sha256"]
    return {"verdict": result.verdict, "candidate": wanted, "same": result.receipt["subject"]["sha256"] == wanted,
            "opened": result.facts["vm"]["attached"]}


@attached.contrasting("Put other bytes under the same name, once before the start and once while the guest runs.",
                      expected="Neither run is about the ISO of the receipt.",
                      require={"before": ["Not run", 0, "medium"], "during": ["Not run", 1, "harness"], "changed": True}, inputs=(ISO,))
def another_file(work):
    iso = medium(work)
    try:
        receipt = sidecar(work, iso)

        def swap():
            other = iso.with_name("other.iso")
            other.write_bytes(iso.read_bytes() + b"x")
            other.replace(iso)

        during = Run(iso, HEALTHY, "--build-receipt", str(receipt), meanwhile=swap)
        before = Run(iso, HEALTHY, "--build-receipt", str(receipt))
    finally:
        iso.unlink()
    return {"before": [before.verdict, before.started, before.classification["cause"]], "beforeReason": before.receipt["observation"]["rationale"],
            "during": [during.verdict, during.started, during.classification["cause"]],
            "changed": "the medium changed" in during.receipt["observation"]["rationale"]}


life = ticket(264, "Harness lifecycle test")


@life.reference("Play a whole life of a UEFI guest.", expected="A record for the launch, the interaction, the shutdown and the clean-up.",
                require={"steps": ["preflight", "launch", "interaction", "shutdown", "cleanup"], "verdict": "Pass", "left": [], "machineGone": True},
                inputs=(ISO,))
def whole_life(work):
    console = ('BdsDxe: starting Boot0001 "UEFI QEMU DVD-ROM"', *CONSOLE[1:])
    facts = {command: text.replace("bios", "uefi") for command, text in HEALTHY["facts"].items()}
    result = run(work, {**HEALTHY, "console": console, "facts": facts}, firmware="uefi")
    return {"steps": [step["step"] for step in result.lifecycle], "lifecycle": result.lifecycle, "verdict": result.verdict,
            "left": result.left, "machineGone": result.lifecycle[-1]["machineGone"]}


@life.contrasting("Stop the harness after the launch and before anybody talked to the guest.",
                  expected="A failure of the harness and no verdict about the guest. What was disposable is gone.",
                  require={"steps": ["preflight", "launch", "shutdown", "cleanup"], "verdict": "Not run", "outcome": "unverified", "cause": "harness",
                           "left": [], "machineGone": True}, inputs=(ISO,))
def stopped_harness(work):
    def stop():
        raise KeyboardInterrupt("stopped by the operator")
    result = run(work, firmware="uefi", meanwhile=stop)
    return {"steps": [step["step"] for step in result.lifecycle], **result.short(), "left": result.left,
            "machineGone": result.lifecycle[-1]["machineGone"], "result": result.receipt["observation"]["result"]}


# OSB-279 to OSB-282 and OSB-288 to OSB-290: who stopped a start.

stage = ticket(279, "Stage classification vectors")


@stage.reference("Classify a trace with every stage from the launch to the answer.", expected="One outcome, and each stage accounted for.",
                 require={"outcome": "usable-shell", "states": dict.fromkeys(STAGES, "confirmed")}, inputs=HARNESS)
def every_stage(work):
    found = attempts.classify(trace(*CONSOLE, typed=QUESTION))
    return {"outcome": found["outcome"], "states": states(found)}


@stage.contrasting("Take the line of the root transfer out, once with and once without what followed it.",
                   expected="The last confirmed stage is the one before it, and the transfer is unknown.",
                   require={name: {"outcome": "unverified", "lastConfirmed": "live-root", "nextUnknown": "root-transfer", "later": later}
                            for name, later in (("later", "seen after a gap"), ("nothingLater", "not reached"))}, inputs=HARNESS)
def no_transfer(work):
    result = {}
    for name, lines, typed in (("later", (*CONSOLE[:5], *CONSOLE[6:]), QUESTION), ("nothingLater", CONSOLE[:5], QUESTION[:1])):
        found = attempts.classify(trace(*lines, typed=typed))
        result[name] = {key: found[key] for key in ("outcome", "lastConfirmed", "nextUnknown")} | {"later": states(found)["target-init"]}
    return result


bounded = ticket(280, "Bounded diagnostic sample")
SMALL = {"first": 6, "last": 4, "bytes": 1200}


@bounded.reference("Sample a healthy start with the usual budget.", expected="The identity of the capture and its end are kept, and nothing is left out.",
                   require={"identity": True, "end": "stopped by the test", "omitted": {"lines": 0, "repetitions": 0, "characters": 0}, "failure": None},
                   inputs=HARNESS)
def normal_start(work):
    data = trace(*CONSOLE, typed=QUESTION)
    found = attempts.sample(data)
    return {"identity": found["capture"]["sha256"] == evidence.sha256(data).hexdigest() and found["capture"]["session"] == "a",
            "end": found["capture"]["end"], "omitted": found["omitted"], "failure": found["firstFailure"], "budget": found["budget"]}


@bounded.contrasting("Flood a trace with 5000 repeated and 5000 different notices around two failures, with a small budget.",
                     expected="The first failure stays, and what was left out is counted.",
                     require={"failure": f"{LIVE} STOP at medium: no-medium: none", "withinBudget": True, "counted": True, "end": "stopped by the test",
                              "repetitions": 4999}, inputs=HARNESS)
def flood(work):
    lines = (*CONSOLE[:3], *("[    1.000000] the same notice",) * 5000, f"{LIVE} STOP at medium: no-medium: none",
             *(f"[    2.000000] notice {number}" for number in range(5000)), "[    9.000000] Kernel panic - not syncing: later")
    found = attempts.sample(trace(*lines), budget=SMALL)
    size = sum(len(row["text"]) for row in found["lines"])
    kept = sum(row["times"] for row in found["lines"])
    return {"failure": found["firstFailure"]["text"], "lines": [row["text"] for row in found["lines"]], "withinBudget": size <= SMALL["bytes"],
            "omitted": found["omitted"], "repetitions": found["omitted"]["repetitions"], "end": found["capture"]["end"],
            "counted": len(found["lines"]) + found["omitted"]["lines"] + found["omitted"]["repetitions"] == len(lines) + 1, "keptRecords": kept}


clean = ticket(281, "Redaction comparison", "The names and paths are made up for this case.", GUEST)
DIGEST = "sha256:" + "4d" * 32


@clean.reference("Export a start whose lines have harmless labels and a digest.", expected="The digest and every stage stay, and nothing is replaced.",
                 require={"digest": True, "stages": STAGES, "redactions": 0}, inputs=HARNESS)
def harmless(work):
    found = attempts.export(trace(*CONSOLE, f"candidate {DIGEST} label FEROX_010A1", typed=QUESTION), private=["dummy-user", "/srv/dummy"])
    return {"digest": DIGEST in json.dumps(found), "redactions": found["redactions"],
            "stages": [row["stage"] for row in found["classification"]["stages"] if row["state"] == "confirmed"]}


@clean.contrasting("Put marked dummy names, an address and absolute paths of a workspace into the console and into the failure's own line.",
                   expected="None of them is in the export, and the failure is classified as before.",
                   require={"left": [], "same": True, "failure": {"stage": "live-medium", "what": "early-stop"}}, inputs=HARNESS)
def private_values(work):
    marked = ["dummy-user", "/srv/dummy/workspace/ferox", "/home/dummy-person/src", "/__w/dummy-build/out", "dummy.person@example.invalid", "dummy-host"]
    data = trace(*CONSOLE[:3], f"built by dummy-user on dummy-host in {marked[1]}", f"map file={marked[2]}/a.o and {marked[3]}", f"mail {marked[4]}",
                 f"candidate {DIGEST}", f"{LIVE} STOP at medium: no-medium: asked by dummy-user from {marked[1]}/x")
    before, after = attempts.classify(data), attempts.export(data, private=["dummy-user", "/srv/dummy/workspace", "dummy-host"])
    text = json.dumps(after)
    return {"left": [value for value in (*marked, "dummy") if value in text], "redactions": after["redactions"], "digest": DIGEST in text,
            "failure": {key: after["classification"]["failure"][key] for key in ("stage", "what")}, "line": after["classification"]["failure"]["text"],
            "same": [before[key] for key in ("outcome", "cause", "lastConfirmed", "nextUnknown")]
            == [after["classification"][key] for key in ("outcome", "cause", "lastConfirmed", "nextUnknown")]}


inputs = ticket(282, "Prelaunch failure matrix")


@inputs.reference("Start a valid plan whose guest stops after the firmware's first checkpoint.", expected="What follows is attributed to the guest.",
                  require={"machinesStarted": 1, "outcome": "guest-failed", "cause": "guest", "lastConfirmed": "firmware-route", "verdict": "Fail"}, inputs=(ISO,))
def past_the_firmware(work):
    return run(work, {**HEALTHY, "console": (), "end": "guest-reset"}).short()


@inputs.contrasting("Withhold the firmware of each machine, and then the ISO.", expected="The laboratory is not available, and there is no verdict about a guest.",
                    require={name: ["Not run", 0, "not-started", "infrastructure"] for name in ("biosFirmware", "uefiFirmware", "medium")}, inputs=(ISO,))
def withheld(work):
    def row(result):
        return [result.verdict, result.started, result.classification["outcome"], result.classification["cause"]]
    return {"biosFirmware": row(run(work, firmware_files=False)), "uefiFirmware": row(run(work, firmware="uefi", firmware_files=False)),
            "medium": row(Run(work / "absent.iso"))}


# OSB-283 to OSB-287: one damaged part of a medium.

def intact(work: Path, part: str) -> dict:
    iso = medium(work)
    try:
        found = media_check.check(iso, evidence.parse_json(sidecar(work, iso).read_bytes())["image"])
        return {"accepted": found["accepted"], "medium": found["medium"], "part": found["parts"][part]}
    finally:
        iso.unlink()


def damaged(work: Path, name: str) -> dict:
    """Read a copy with one change, and offer it to the boot test under the receipt of the original."""
    iso = medium(work)
    try:
        receipt, original = sidecar(work, iso), media_check.digest(iso)
        with media_fault_test.damaged(iso, work, name) as (copy, change):
            found = media_check.check(copy)
            result = Run(copy, HEALTHY, "--build-receipt", str(receipt))
        return {"change": change, "code": found["parts"][found["stopsAt"]]["code"], **media_fault_test.short(found), "machinesStarted": result.started,
                "cause": result.classification["cause"], "verdict": result.verdict, "original": media_check.digest(iso) == original}
    finally:
        iso.unlink()


def refused(part: str, code: str, others: list[str]) -> dict:
    return {"stopsAt": part, "code": code, "intact": others, "machinesStarted": 0, "cause": "medium", "verdict": "Not run", "original": True}


PARTS = list(media_check.PARTS)
length = ticket(283, "Truncated-media comparison", MEDIUM)


@length.reference("Read the length of the ISO and the end of its last file.", expected="The source is accepted, with its length and digest.",
                  require={"accepted": True}, inputs=(ISO, POLICY))
def whole_medium(work):
    return intact(work, "length")


@length.contrasting("Take the last MiB from a copy.", expected="The copy is refused before a start, and the original keeps its identity.",
                    require={key: value for key, value in refused("length", "truncated-medium", []).items() if key != "intact"}, inputs=(ISO, POLICY))
def truncated(work):
    return damaged(work, "truncated")


catalog = ticket(284, "BIOS damaged-catalog receipt", MEDIUM)


@catalog.reference("Follow the boot catalog's BIOS entry.", expected="The entry leads to ISOLINUX and its configuration.",
                   require={"accepted": True, "loader": "/boot/syslinux/isolinux.bin"}, inputs=(ISO, POLICY))
def whole_catalog(work):
    found = intact(work, "bios-catalog")
    return {**found, "loader": found["part"]["loader"]}


@catalog.contrasting("Empty the sector of the boot catalog of a copy.", expected="The reader stops at the catalog, and nothing is said about a kernel.",
                     require=refused("bios-catalog", "damaged-catalog", ["length", "initial-archive", "packed-root"]), inputs=(ISO, POLICY))
def no_catalog(work):
    return damaged(work, "no-catalog")


efi = ticket(285, "UEFI damaged-media receipt", MEDIUM)


@efi.reference("Follow the boot catalog's UEFI entry into the EFI image.", expected="The loader that the firmware looks for is there.",
               require={"accepted": True, "loader": "/efi/boot/bootx64.efi"}, inputs=(ISO, POLICY))
def whole_efi_image(work):
    found = intact(work, "efi-image")
    return {**found, "loader": found["part"]["loader"]}


@efi.contrasting("Leave the EFI image, its entry and its partition out of a copy.", expected="The assembly for UEFI is at fault. The root and the BIOS route are intact.",
                 require=refused("efi-image", "missing-boot-entry", ["length", "bios-catalog", "initial-archive", "packed-root"]), inputs=(ISO, POLICY))
def no_efi_image(work):
    return damaged(work, "no-efi-image")


early = ticket(286, "Damaged initial archive report", MEDIUM)


@early.reference("Read every copy of the initial archive.", expected="The first program is in each of them.",
                 require={"accepted": True, "copies": 2, "earlyEntry": "init"}, inputs=(ISO, POLICY))
def whole_archive(work):
    found = intact(work, "initial-archive")
    return {**found, "copies": len(found["part"]["copies"]), "earlyEntry": found["part"]["earlyEntry"]}


@early.contrasting("Empty the second half of the initial archive of a copy.",
                   expected="Early userspace is incomplete. That is no failure to find the live root.",
                   require=refused("initial-archive", "invalid-archive", ["length", "bios-catalog", "efi-image", "packed-root"]), inputs=(ISO, POLICY))
def short_archive(work):
    return damaged(work, "short-archive")


packed = ticket(287, "Root corruption comparison", MEDIUM)


@packed.reference("Read the whole packed root and compare it with its recorded digest.", expected="The path and the digest of the control.",
                  require={"accepted": True, "path": "/ferox/x86_64/airootfs.sfs"}, inputs=(ISO, POLICY))
def whole_root(work):
    found = intact(work, "packed-root")
    return {**found, "path": found["part"]["path"]}


@packed.contrasting("Change one byte of the packed root of a copy.", expected="The root is refused before it is mounted. The rest of the medium is intact.",
                    require=refused("packed-root", "wrong-record", ["length", "bios-catalog", "efi-image", "initial-archive"]), inputs=(ISO, POLICY))
def changed_root(work):
    return damaged(work, "changed-root")


after = ticket(288, "Post-handoff failure trace")


@after.reference("Play the markers of the medium, the mount and the start.", expected="The transfer and the usable shell are confirmed.",
                 require={"verdict": "Pass", "outcome": "usable-shell", "transfer": "confirmed", "shell": "confirmed"}, inputs=(ISO,))
def goes_on(work):
    result = run(work)
    found = states(result.classification)
    return {**result.short(), "transfer": found["root-transfer"], "shell": found["answer"]}


@after.contrasting("Let the first program of the live root end before the login.", expected="The stage after the transfer failed, and not the medium.",
                   require={"verdict": "Fail", "outcome": "guest-failed", "lastConfirmed": "root-transfer", "stage": "target-init", "what": "kernel-panic",
                            "medium": "confirmed"}, inputs=(ISO,))
def init_ends(work):
    result = run(work, {**HEALTHY, "console": (*CONSOLE[:6], "[    9.000000] Kernel panic - not syncing: Attempted to kill init!"), "shell": False})
    found = result.classification
    return {**result.short(), "stage": found["failure"]["stage"], "what": found["failure"]["what"], "medium": states(found)["live-medium"]}


console = ticket(289, "Console loss resolution")


@console.reference("Compare the trace of a healthy start with what the machine says about the guest.", expected="Both say that the guest ran until the test ended it.",
                   require={"answer": "confirmed", "end": "stopped by the test", "guest": "running"}, inputs=(ISO,))
def whole_capture(work):
    result = run(work)
    return {"answer": states(result.classification)["answer"], "end": result.lifecycle[-2]["by"], "guest": result.lifecycle[-2]["guest"], **result.short()}


@console.contrasting("Close only the console connection, once while the guest goes on and once before it shuts itself down. In other starts, let QEMU "
                     "die, and let the guest end itself.",
                     expected="The losses leave the guest unverified. Only the guest that ended while it was watched is called a failure.",
                     require={"lost": ["Not run", "unverified", "capture", "running", None], "lostThenEnded": ["Not run", "unverified", "capture", None, None],
                              "died": ["Not run", "unverified", "infrastructure", None, None], "ended": ["Fail", "guest-failed", "guest", None, "ended"]}, inputs=(ISO,))
def lost_capture(work):
    def row(result):
        found = result.classification
        return [result.verdict, found["outcome"], found["cause"], result.lifecycle[-2]["guest"], found["failure"] and found["failure"]["what"]]
    return {"lost": row(run(work, {**HEALTHY, "loseConsole": True})),
            "lostThenEnded": row(run(work, {**HEALTHY, "console": CONSOLE[:6], "loseConsole": True, "end": "guest-shutdown"})),
            "died": row(run(work, {**HEALTHY, "console": CONSOLE[:6], "die": True})), "ended": row(run(work, {**HEALTHY, "console": CONSOLE[:6], "end": "guest-reset"}))}


paired = ticket(290, "Paired fault and recovery ledger", MEDIUM, GUEST)


def fault_and_control(work: Path, name: str, scene: dict) -> tuple[dict, dict, str]:
    iso = medium(work)
    try:
        original = media_check.digest(iso)
        with media_fault_test.damaged(iso, work, name) as (copy, change):
            found = media_check.check(copy)
        control = Run(iso, scene, "--total-timeout", "5")
        return ({"change": change, "sha256": found["medium"]["sha256"], "observed": found["stopsAt"]},
                {"sha256": control.receipt["subject"]["sha256"], "outcome": control.classification["outcome"]}, original)
    finally:
        iso.unlink()


@paired.reference("Damage a copy in each of the five ways, and start the unchanged ISO after each.",
                  expected="Every line has the original digest, one change and a healthy start.",
                  require={"conclusive": True, "observed": PARTS, "oneOriginal": True, "copies": 5}, inputs=(ISO, POLICY))
def each_with_a_control(work):
    rows = [fault_and_control(work, name, HEALTHY) for name in media_fault_test.CHANGES]
    found = attempts.ledger(rows[0][2], [row[:2] for row in rows])
    return {**found, "observed": [row["observed"] for row in found["pairs"]], "oneOriginal": len({row[2] for row in rows}) == 1,
            "copies": len({row["changed"] for row in found["pairs"]} - {found["original"]})}


@paired.contrasting("Let the control after a fault stay without a shell, leave another fault without any control, and start another ISO as the control "
                    "of a third.",
                    expected="The cause of each fault is inconclusive.",
                    require={"conclusive": False, "attributions": ["inconclusive"] * 3}, inputs=(ISO, POLICY))
def no_healthy_control(work):
    fault, control, original = fault_and_control(work, "changed-root", {**HEALTHY, "console": CONSOLE[:4], "shell": False})
    found = attempts.ledger(original, [(fault, control), (fault, None), (fault, {"sha256": fault["sha256"], "outcome": "usable-shell"})])
    return {**found, "attributions": [row["attribution"] for row in found["pairs"]]}


tickets = (plan, offline, devices, mode, cutoff, challenge, attached, life, stage, bounded, clean, inputs, length, catalog, efi, early, packed, after,
           console, paired)
