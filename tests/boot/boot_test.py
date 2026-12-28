#!/usr/bin/env python3
"""Boot an ISO or a raw disk through real firmware and prove an interactive serial shell.

Follows docs/architecture/target-contract: shell prompt, then a fresh challenge, then its exact
answer, in one console session and before deadlines pinned at launch. Writes receipt.json,
facts.json and the console transcript to --out. Exit status: 0 Pass, 1 Fail, 2 Not run.

Nothing starts unless image/targets.json has the machine, and with --build-receipt unless the ISO is the very image of that
build receipt. A guest that failed is a Fail. When the harness stopped, or the capture or QEMU itself was lost, there is no
verdict about the guest and the result is Not run. diagnostic.json says how far the start came, without values of this computer.
"""

import argparse
import getpass
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs under sudo

import attempts
import launch_plan
import media_check
from launch_plan import Refusal
from serial_vm import (CONSOLE, AcceleratorMismatch, CaptureLost, SerialClosed, SerialTimeout, SerialVM,
                       VMUnavailable, sha256)

import trace_view

HERE = Path(__file__).resolve().parent
PROCEDURE = "interactive-shell-over-serial"
ROOT = HERE.parents[1]
PROCEDURE_FILES = ("boot_test.py", "serial_vm.py", "trace_view.py", "launch_plan.py", "attempts.py", "media_check.py")
EXIT_STATUS = {"Pass": 0, "Fail": 1, "Not run": 2}

# Longest wait in seconds for each next checkpoint, and for the whole observation. They bound
# a stuck run; they are not calibrated and say nothing about how fast Ferox should boot.
BUDGETS = {
    "kvm": {"firmware-route": 60, "live-userspace": 240, "shell-prompt": 180,
            "challenge-response": 60, "total": 600},
    "tcg": {"firmware-route": 120, "live-userspace": 1500, "shell-prompt": 900,
            "challenge-response": 180, "total": 2700},
}

# Console text after which the declared boot can no longer succeed.
DEAD_END = (r"Kernel panic - not syncing[^\n]*|BdsDxe: failed to (?:load|start) [^\n]*"
            r"|BdsDxe: No bootable option[^\n]*|You are in (?:emergency|rescue) mode[^\n]*"
            r"|[Ff]alling back to interactive prompt[^\n]*|grub rescue>")

# The live system's greeting or a getty, but not the boot menu's or the initramfs's greeting.
USERSPACE = r"Welcome to (?!GRUB)(?![^\n]*initramfs)[^\n]+!|login: "

GUEST_FACTS = {
    "osRelease": "cat /etc/os-release",
    # Let the boot finish first. "degraded" is recorded, not judged.
    "systemState": "timeout 150 systemctl is-system-running --wait >/dev/null; systemctl is-system-running",
    "failedUnits": "SYSTEMD_COLORS=0 systemctl list-units --failed --plain --no-legend --no-pager",
    # The text on the first screen console, which a person sees instead of the serial line.
    "screen": "(set -o pipefail; sudo -n cat /dev/vcs1 | tr -d '\\0' | fold -w 80 | grep -v '^ *$')",
    "links": "ip -br link",
    # The target and the optional paths are independent observations. A missing optional
    # directory is normal only when its parent is accessible; a failed scan is not absence.
    "defaultTarget": "systemctl get-default",
    "choices": (
        "(for parent in /etc /var/lib /usr/share; do "
        '[[ -d "$parent" && -r "$parent" && -x "$parent" ]] && ls -A -- "$parent" >/dev/null || exit 1; done; '
        'scan() { local dir=$1; shift; '
        'if [[ ! -e "$dir" && ! -L "$dir" ]]; then return 0; fi; '
        '[[ -d "$dir" && -r "$dir" && -x "$dir" ]] || return 1; '
        'find -H "$dir" -mindepth 1 -maxdepth 1 "$@" -print; }; '
        "scan /etc/ferox \\( -name 'profile*' -o -name 'desktop*' \\) && "
        "scan /var/lib/ferox -name 'profile*' && scan /usr/share/ferox -name 'profile*' && "
        "scan /usr/share/xsessions ! -name '.*' && scan /usr/share/wayland-sessions ! -name '.*')"
    ),
    "cmdline": "cat /proc/cmdline",
    "kernel": "uname -r",
    "firmware": (
        "(for parent in /sys /sys/firmware; do "
        '[[ -d "$parent" && -r "$parent" && -x "$parent" ]] || exit 1; done; '
        "if [[ -d /sys/firmware/efi ]]; then echo uefi; "
        "elif [[ -e /sys/firmware/efi || -L /sys/firmware/efi ]]; then exit 1; else echo bios; fi)"
    ),
    "secureBootVariable": "od -An -tu1 -j4 /sys/firmware/efi/efivars/SecureBoot-*",
}


class DeadEnd(Exception):
    """The guest reported a state from which the expected checkpoint cannot follow."""


class Observation:
    """The ordered checkpoints of one run, on the single clock that started at launch."""

    def __init__(self, vm, budgets):
        self.vm = vm
        self.budgets = budgets
        self.checkpoints = []
        self.stage = None  # the next expected checkpoint ...
        self.deadline = 0  # ... and its cutoff in seconds since launch

    def begin(self, stage):
        """Set the cutoff for the next checkpoint: its own budget or the total, if earlier."""
        last = self.checkpoints[-1]["seconds"] if self.checkpoints else 0
        self.stage = stage
        self.deadline = min(self.budgets["total"], last + self.budgets[stage])

    def remaining(self):
        return max(0, self.deadline - self.vm.elapsed())

    def reached(self, seconds):
        self.checkpoints.append({"stage": self.stage, "seconds": round(seconds, 3)})
        self.vm.note(f"checkpoint: {self.stage}")
        print(f"{seconds:8.1f} s  {self.stage}", flush=True)
        self.stage = None

    def missed(self, reason):
        """Say which checkpoint is missing, the cutoff that applied and what came last."""
        last = self.checkpoints[-1] if self.checkpoints else {"stage": "launch", "seconds": 0}
        cutoff = "total" if self.deadline == self.budgets["total"] else "stage"
        return (f"{self.stage} not reached (stopped at {self.vm.elapsed():.0f} s, {cutoff} cutoff "
                f"{self.deadline:.0f} s, last checkpoint {last['stage']} at {last['seconds']:.0f} s): {reason}")

    def wait(self, stage, pattern):
        """Wait for console text, giving up early when the boot has visibly failed."""
        self.begin(stage)
        while True:
            try:
                match = self.vm.expect(rf"(?P<dead>{DEAD_END})|{pattern}",
                                       min(2, self.remaining()), consume=False)
            except SerialClosed:
                raise
            except SerialTimeout:
                if "No bootable device." in self.vm.firmware_log():
                    self.vm.note(f"{attempts.FIRMWARE}No bootable device.")
                    raise DeadEnd("SeaBIOS: No bootable device") from None
                if self.remaining() <= 0:
                    raise SerialTimeout(f"nothing more came; {self.vm.tail()}") from None
                continue
            if match["dead"]:
                raise DeadEnd(match["dead"].strip())
            self.reached(self.vm.observed_at(match))
            return

    def wait_firmware_route(self, optical):
        """Wait until the firmware itself says that it starts the declared medium."""
        if self.vm.firmware == "uefi":
            # OVMF names the option it starts on the console; bootindex makes ours the first.
            name = r"UEFI QEMU DVD-ROM" if optical else r"(?!UEFI QEMU DVD-ROM)"
            self.wait("firmware-route", rf'BdsDxe: starting Boot[0-9A-F]{{4}} "{name}')
            return
        self.begin("firmware-route")
        route = "Booting from DVD/CD..." if optical else "Booting from Hard Disk..."
        while route not in self.vm.firmware_log():
            if self.remaining() <= 0:
                raise SerialTimeout(f"SeaBIOS did not report {route!r}")
            time.sleep(0.1)
        self.reached(self.vm.elapsed())


def collect_guest_facts(vm, prompt, total):
    """Ask the proven shell about the system it runs in. A question without answer stays None."""
    facts = {}
    try:
        vm.run("sudo -n dmesg -n 1 || dmesg -n 1", prompt, min(30, max(1, total - vm.elapsed())))
    except SerialTimeout:
        vm.send("\x03\r")  # only makes the console quieter; go on without it
    for name, command in GUEST_FACTS.items():
        facts[name] = None
        for _ in range(2):  # a kernel message can still split a marker line
            remaining = total - vm.elapsed()
            if remaining <= 1:
                break
            try:
                status, output = vm.run(command, prompt, min(180, remaining))
            except SerialClosed:
                raise
            except SerialTimeout:
                vm.send("\x03\r")
                continue
            facts[name] = {"status": status, "output": output}
            break
    return facts


def observed_output(facts, name):
    """An actual successful command, not a partial answer or an unanswered question."""
    fact = facts.get(name) or {}
    output = fact.get("output")
    return output if fact.get("status") == 0 and isinstance(output, str) else None


def os_release_id(facts):
    output = observed_output(facts, "osRelease")
    match = re.search(r"^ID=[\"']?([^\"'\n]*)", output or "", re.MULTILINE)
    return match[1] if match else None


def judge_guest(facts, firmware, subject_kind):
    """Return why this guest is not the declared subject, or None."""
    if subject_kind == "image" and os_release_id(facts) != "ferox":
        return f"/etc/os-release ID is {os_release_id(facts)!r}, not 'ferox'"
    if subject_kind == "image":
        units = observed_output(facts, "failedUnits")
        if units is None:
            return "the guest did not say which units failed"
        if units.strip():
            return "units failed: " + ", ".join(line.split()[0] for line in units.strip().splitlines())
        if not re.search(r"live@ferox|login:", observed_output(facts, "screen") or ""):
            return "no prompt on the first screen console"
        links = [line.split()[0] for line in (observed_output(facts, "links") or "").splitlines() if line.strip()]
        if links != ["lo"]:
            return f"the guest must have no network card, and it shows {links or 'nothing'}"
        target = observed_output(facts, "defaultTarget")
        choices = observed_output(facts, "choices")
        if target != "multi-user.target" or choices != "":
            return (f"a desktop or a profile is selected, or their state is unknown: "
                    f"target={target!r}, choices={choices!r}")
    seen = observed_output(facts, "firmware")
    if seen not in ("bios", "uefi"):
        return "the guest did not report its firmware"
    if seen != firmware:
        return f"the guest reports a {seen} boot, not {firmware}"
    return None


def observe(run, args, record):
    """Follow the protocol; return None for a Pass or why the guest is not the declared subject."""
    vm = run.vm
    user = args.login or ("live" if args.subject_kind == "image" else "root")
    prompt = rf"\[{re.escape(user)}@ferox [^\]]*\][#$] "

    run.wait_firmware_route(optical=args.iso is not None)
    # systemd's greeting may be missing on a quiet console; a login or shell implies userspace.
    run.wait("live-userspace", rf"{USERSPACE}|{prompt}")
    if args.login:
        run.begin("shell-prompt")
        password = args.password_file.read_text(encoding="utf-8").rstrip("\n")
        run.reached(vm.observed_at(vm.login(user, password, prompt, run.remaining())))
    else:
        run.wait("shell-prompt", prompt)
    run.begin("challenge-response")
    answer = vm.challenge(prompt, run.remaining())
    run.reached(answer.answered_at)
    record["challenge"] = {
        "nonce": answer.nonce, "command": answer.command, "expected": answer.expected,
        "attempts": answer.attempts, "promptSeconds": round(answer.prompt_at, 3),
        "sentSeconds": round(answer.sent_at, 3), "answeredSeconds": round(answer.answered_at, 3),
    }
    record["guest"] = collect_guest_facts(vm, prompt, run.budgets["total"])
    return judge_guest(record["guest"], args.firmware, args.subject_kind)


class WrongMedium(VMUnavailable):
    """The ISO is not the candidate, or it is damaged. No guest was started."""


def wrong_build(args, found):
    """Why the ISO with the digest `found` is not the one that a build receipt describes, or None."""
    built = json.loads(args.build_receipt.read_text(encoding="utf-8"))
    if built.get("kind") != "ferox-image-build":
        return f"{args.build_receipt.name} is no build receipt"
    wanted = built["image"]["sha256"]
    if wanted == found:
        return None
    # The digest already decides. Say where the ISO differs, so that nobody looks for a fault of the guest.
    return (f"the ISO is {found}, and {args.build_receipt.name} is about {wanted}; "
            f"{media_check.explain(media_check.check(args.iso, built['image']))}")


def same_file(path):
    """What changes when somebody replaces or rewrites a file, without reading all of it again."""
    seen = os.stat(path)
    return seen.st_dev, seen.st_ino, seen.st_size, seen.st_mtime_ns


def private(args):
    """Values that say who and where this computer is."""
    places = {path for one in (args.subject.parent, args.out, ROOT, Path.home(), args.build_receipt and args.build_receipt.parent)
              if one for path in (str(one), str(one.resolve())) if path not in (".", "/")}
    names = {getpass.getuser(), os.uname().nodename} - {"root", "live", "ferox", "localhost"}
    return places | {name for name in names if len(name) > 2}


def redacted(text, args):
    """Values of the computer that runs this say who and where it is, and nothing about the guest."""
    for value in sorted(private(args), key=len, reverse=True):
        if "/" in value:
            text = text.replace(value, "...")
    return text


def repository_state():
    def git(*arguments):
        # The checkout may belong to another user when this runs under sudo.
        return subprocess.run(["git", "-c", f"safe.directory={ROOT}", "-C", ROOT, *arguments],
                              check=True, capture_output=True, text=True).stdout.strip()
    return git("rev-parse", "HEAD"), bool(git("status", "--porcelain", "--untracked-files=no"))


def host_cpu():
    match = re.search(r"^model name\s*:\s*(.*)$", Path("/proc/cpuinfo").read_text(), re.MULTILINE)
    return match[1] if match else None


def describe_target(args, identity):
    files = ", ".join(f"{Path(path).name} sha256 {digest}"
                      for path, digest in identity.get("firmwareFiles", {}).items())
    medium = "ISO as read-only optical media" if args.iso else "raw virtio disk, writes discarded"
    return (f"x86_64 QEMU {identity.get('qemu', 'not started')} ({identity.get('qemuPackage', '')}), "
            f"machine {identity.get('machine', 'not started')}, "
            f"accelerator {identity.get('accelerator', 'not started')} (requested {args.accel}), "
            f"firmware {args.firmware} [{files}], Secure Boot off, {medium}, no network card, "
            f"{args.memory} MiB, 2 vCPU, serial {CONSOLE}")


def summarize(record, reason):
    if "challenge" not in record:
        return reason
    answer, guest = record["challenge"], record.get("guest", {})

    def output(name, statuses):
        fact = guest.get(name)
        return fact["output"].strip() if fact and fact["status"] in statuses else None

    state = output("systemState", (0, 1)) or "unknown"  # status 1: any state but "running"
    failed = output("failedUnits", (0,))
    units = "unknown" if failed is None else ", ".join(
        line.split()[0] for line in failed.splitlines()) or "none"
    text = (f"Interactive shell proven: prompt at {answer['promptSeconds']:.1f} s, exact answer at "
            f"{answer['answeredSeconds']:.1f} s on attempt {answer['attempts']}. os-release ID: "
            f"{os_release_id(guest)}. systemd state: {state}. Failed units: {units}.")
    if links := output("links", (0,)):
        text += f" Network links: {', '.join(line.split()[0] for line in links.splitlines())}."
    if target := observed_output(guest, "defaultTarget"):
        text += f" Default target: {target}."
    choices = observed_output(guest, "choices")
    if choices is not None:
        text += f" Desktop sessions and profiles: {', '.join(choices.split()) or 'none'}."
    return f"{reason}. {text}" if reason else text


def evidence_pointer(transcript):
    """The run whose artifact has the files, if there is one, and the digest of the raw transcript."""
    server, repository, run = (os.environ.get(name) for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    place = (f"{server}/{repository}/actions/runs/{run}, attempt {os.environ.get('GITHUB_RUN_ATTEMPT', '1')}, " if run else "")
    return place + (f"transcript.jsonl sha256 {transcript}" if transcript else "facts.json")


def build_receipt(args, record, identity, verdict, reason, revision, dirty):
    subject = {"kind": args.subject_kind, "identity": args.subject.name}
    if record["subjectSha256"]:
        subject["sha256"] = record["subjectSha256"]
    route = "OPTICAL" if args.iso else "DISK"
    prefix = "FIXTURE-" if args.subject_kind == "fixture" else ""
    if args.iso:  # row names of the boot and recovery evidence matrix
        row = "BOOT-KVM" if args.accel == "kvm" else f"BOOT-{args.firmware.upper()}-TCG"
    else:
        row = f"BOOT-DISK-{args.firmware.upper()}-{args.accel.upper()}"
    limitations = [
        "One functional observation of this exact tuple; not a milestone or release decision and "
        "not evidence about physical hardware, other firmware or accelerators, or speed.",
        "The QEMU version and machine are those of the host, not an owner-approved target.",
    ]
    if args.subject_kind == "fixture":
        limitations.append("The subject is a stand-in that exercises the harness. It is not Ferox.")
    if dirty:
        limitations.append("The checkout had local changes on top of the source revision.")
    observation = {
        "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "evidencePointer": evidence_pointer(record.get("transcriptSha256")),
        "result": ("The guest was started, and no verdict about it was reached." if "session" in record else
                   "Nothing was booted.") if verdict == "Not run" else summarize(record, reason) + record.get("build", ""),
        "limitations": limitations,
    }
    if reason:
        observation["rationale"] = reason
    return {
        "schemaVersion": "1.0",
        "criterionId": f"{prefix}{row}/serial",
        "source": {"revision": revision},
        "subject": subject,
        "target": {"id": f"x86_64-qemu-{args.firmware}-{args.accel}-{route.lower()}", "modality": "vm",
                   "configuration": describe_target(args, identity)},
        "procedure": {"id": PROCEDURE, "revision": procedure_revision()},
        "observation": observation,
    }


def procedure_revision():
    """sha256 over the files that make a receipt, in this order, as they are."""
    procedure = hashlib.sha256()
    for name in PROCEDURE_FILES:
        procedure.update((HERE / name).read_bytes())
    return procedure.hexdigest()


def parse_arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    medium = parser.add_mutually_exclusive_group(required=True)
    medium.add_argument("--iso", type=Path, help="boot this ISO as read-only optical media")
    medium.add_argument("--disk", type=Path, help="boot this raw disk image; writes are discarded")
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--accel", choices=("tcg", "kvm"), required=True)
    parser.add_argument("--machine", help="refuse any other machine than the one on which this firmware is tested")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--memory", type=int, default=2048, metavar="MiB")
    parser.add_argument("--total-timeout", type=int, metavar="S", help="replace the total budget")
    parser.add_argument("--login", metavar="USER", help="log in; without it autologin is expected")
    parser.add_argument("--password-file", type=Path)
    parser.add_argument("--subject-kind", choices=("image", "fixture"), default="image")
    parser.add_argument("--build-receipt", type=Path, metavar="FILE", help="refuse an ISO that is not the image of this receipt")
    args = parser.parse_args(argv)
    if bool(args.login) != bool(args.password_file):
        parser.error("--login and --password-file belong together")
    if args.build_receipt and not (args.iso and args.subject_kind == "image"):
        parser.error("--build-receipt is about an --iso that is an image")
    args.subject = args.iso or args.disk
    return args


def stop_on_signal(number, _frame):
    raise KeyboardInterrupt(f"stopped by {signal.Signals(number).name}")


def main(argv=None):
    args = parse_arguments(argv)
    signal.signal(signal.SIGTERM, stop_on_signal)  # leave a receipt when a CI job is cancelled
    args.out.mkdir(parents=True, exist_ok=True)
    for name in ("receipt.json", "facts.json", "transcript.jsonl", "trace.txt", "trace-index.json", "diagnostic.json",
                 "lifecycle.json"):
        (args.out / name).unlink(missing_ok=True)  # never leave an earlier run's evidence behind

    budgets = dict(BUDGETS[args.accel])
    if args.total_timeout:
        budgets["total"] = args.total_timeout
    revision, dirty = repository_state()
    record = {"subject": args.subject.name, "subjectSha256": None, "budgetSeconds": budgets,
              "hostCpu": host_cpu()}
    identity, vm, prelaunch, interrupted = {}, None, None, None
    try:
        record["plan"] = launch_plan.plan(launch_plan.Request(
            args.firmware, args.accel, "optical" if args.iso else "disk", machine=args.machine, memory=args.memory))
        before = same_file(args.subject)
        record["subjectSha256"] = sha256(args.subject)
        if args.build_receipt:
            if problem := wrong_build(args, record["subjectSha256"]):
                raise WrongMedium(problem)
            built = json.loads(args.build_receipt.read_text(encoding="utf-8"))
            record["build"] = f" The ISO is the image of build {built['build']['id']}, from commit {built['source']['revision']}."
        media = {"iso": args.iso} if args.iso else {"disks": [args.disk], "snapshot": True}
        vm = SerialVM(**media, firmware=args.firmware, accel=args.accel, memory=args.memory,
                      out_dir=args.out)
        identity = vm.identity
        with vm:
            run = Observation(vm, budgets)
            record |= {"session": vm.session, "checkpoints": run.checkpoints}
            try:
                reason = observe(run, args, record)
            except (CaptureLost, KeyboardInterrupt) as error:
                reason = interrupted = str(error) or "stopped by the operator"
            except (SerialTimeout, DeadEnd) as error:
                reason = str(error)
                if run.stage:
                    reason = run.missed(reason)
            record["elapsedSeconds"] = round(vm.elapsed(), 3)
        if vm.lost and not interrupted:  # seen only when the machine has ended
            reason = interrupted = f"{vm.lost}; {reason}" if reason else vm.lost
        if same_file(args.subject) != before:
            reason = interrupted = "the medium changed while the guest ran, so the run is not about the digest that was read"
        verdict = "Not run" if interrupted else "Fail" if reason else "Pass"
    except Refusal as refusal:
        verdict, reason = "Not run", str(refusal)
        prelaunch = {"cause": "plan", "reason": reason}
    except (OSError, VMUnavailable) as error:
        verdict, reason = "Not run", str(error)
        if "session" in record:
            interrupted = reason
        else:
            prelaunch = {"cause": "medium" if isinstance(error, WrongMedium) else "infrastructure", "reason": reason}
    except AcceleratorMismatch as error:  # QEMU was there, and its guest never ran
        verdict, reason = "Not run", str(error)
        prelaunch = {"cause": "infrastructure", "reason": reason}
    record["lifecycle"] = vm.lifecycle if vm else []

    trace = args.out / "transcript.jsonl"
    exported = attempts.export(trace.read_bytes(), args.subject_kind, private(args), interrupted=interrupted) if trace.exists() \
        and not prelaunch else {"classification": attempts.redacted(attempts.classify(
            None, args.subject_kind, prelaunch=prelaunch), private(args))[0]}
    record["classification"] = exported["classification"]
    if interrupted and record["classification"]["outcome"] == "guest-failed":
        verdict = "Fail"  # what the guest said before the harness stopped still counts
    (args.out / "diagnostic.json").write_text(json.dumps(exported, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("OUTCOME " + " ".join(f"{name}={exported['classification'][name]}" for name in ("outcome", "lastConfirmed", "nextUnknown")))
    if verdict != "Pass":
        print("DIAGNOSTIC " + json.dumps(exported, ensure_ascii=False))

    reason = reason and redacted(reason, args)
    if (args.out / "transcript.jsonl").exists():
        record["transcriptSha256"] = sha256(args.out / "transcript.jsonl")
        index, view = trace_view.look((args.out / "transcript.jsonl").read_bytes())
        (args.out / "trace.txt").write_text(view, encoding="utf-8", errors="backslashreplace")
        (args.out / "trace-index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
        print("TRACE " + json.dumps(index))
        if verdict == "Pass" and not index["eligible"]:
            verdict, reason = "Fail", f"the trace is {index['outcome']}: {'; '.join(index['problems']) or index['witnesses'][-1]['text']}"
    record |= {"verdict": verdict, "reason": reason, "vm": identity}
    (args.out / "facts.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    receipt = build_receipt(args, record, identity, verdict, reason, revision, dirty)
    (args.out / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"{verdict}: {receipt['observation']['result'] if verdict != 'Not run' else reason}")
    print("RECEIPT " + json.dumps(receipt))  # also in the log, where a reviewer can read it without the artifact
    return EXIT_STATUS[verdict]


if __name__ == "__main__":
    sys.exit(main())
