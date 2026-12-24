"""Cases that need a running live system: boot the ISO, ask the guest, and write one receipt for each case.

    def ordinary_start(cases):
        with cases.boot("ordinary") as vm:
            cases.case("OSB-176/ordinary-start", "Start with every service healthy.",
                       expected="...", require={"state": "running"}, observed={"state": cases.ask(vm, "...")})

    sys.exit(main(__doc__, __file__, [ordinary_start]))

With --only, only the named scenarios run, in their order. Those of `always` run too: the others start from what they make.
A case passes when each entry of `require` was observed with exactly that value. --out receives
receipts.json, one receipt file for each case and a directory of console transcripts for each boot.
Exit status: 0 Pass, 1 Fail, 2 Not run.
"""

import argparse
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys

sys.dont_write_bytecode = True  # keep the checkout clean

from boot_test import repository_state, stop_on_signal
from serial_vm import (CONSOLE, LIVE_PROMPT, AcceleratorMismatch, SerialTimeout, SerialVM, VMUnavailable,
                       sha256)

HERE = Path(__file__).resolve().parent
LIVE_SYSTEM = ("systemd", "airootfs overlay")  # the first program and the root of the live system
QUIET = "export SYSTEMD_COLORS=0 SYSTEMD_PAGER="  # systemd's tools: plain text, without a pager


class Cases:
    def __init__(self, args, procedure):
        self.args = args
        self.procedure = procedure
        self.slow = 1 if args.accel == "kvm" else 8  # emulation is many times slower
        self.receipts = []
        self.identity = {}
        self.route = "optical"  # how the machine reaches the ISO
        self.disks = ""  # the disks of the machine, in words, where a case is about them
        self.iso_sha256 = sha256(args.iso)

    def boot(self, name, **options):
        print(f"--- boot {name} ({self.args.firmware}, {self.args.accel})", flush=True)
        vm = SerialVM(**{"iso": self.args.iso, "firmware": self.args.firmware, "accel": self.args.accel,
                         "memory": self.args.memory, "out_dir": self.args.out / name, **options})
        self.identity = vm.identity
        return vm

    def shell_identity(self, vm, prompt=LIVE_PROMPT):
        """Ask the shell behind a prompt, and then what it runs on: a shell of the initramfs can show the same prompt."""
        answer = vm.challenge(prompt, 300 * self.slow)
        _, seen = vm.run("cat /proc/1/comm; awk '$2 == \"/\" { print $1, $3 }' /proc/mounts", prompt, 60 * self.slow)
        program, root = seen.splitlines()
        return answer, {"answered": answer.expected, "firstProgram": program, "root": root,
                        "liveSystem": (program, root) == LIVE_SYSTEM}

    def log_in(self, vm):
        """Wait for the live user's shell, prove that it answers from the live root, and let the start finish."""
        answer, seen = self.shell_identity(vm)
        if not seen["liveSystem"]:
            raise SerialTimeout(f"the shell that answers is not the live system's: {seen}")
        self.settle(vm)
        return answer

    def settle(self, vm):
        """Let the start finish, and keep what it still says out of the answers."""
        vm.run("sudo -n dmesg -n 1", LIVE_PROMPT, 60 * self.slow)  # keep kernel messages out of the answers
        vm.run(QUIET, LIVE_PROMPT, 60 * self.slow)
        vm.run("timeout 150 systemctl is-system-running --wait >/dev/null", LIVE_PROMPT, 180 * self.slow)

    def run(self, vm, command, timeout=60):
        return vm.run(command, LIVE_PROMPT, timeout * self.slow)

    def ask(self, vm, command, timeout=60):
        """Run a command in the live user's shell and return its output, whatever its status."""
        return self.run(vm, command, timeout)[1]

    def case(self, criterion, situation, *, expected, require, observed, limits=()):
        # Through JSON, so that a tuple equals a list, and as text, because in Python True equals 1.
        missed = [key for key, value in require.items()
                  if key not in observed or json.dumps(observed[key], sort_keys=True) != json.dumps(value, sort_keys=True)]
        reason = f"not as required: {', '.join(missed)}" if missed else None
        self.add(criterion, "Fail" if missed else "Pass", f"{situation} Expected: {expected} "
                  f"Observed: {json.dumps(observed, ensure_ascii=False, sort_keys=True)}", limits, reason)

    def not_run(self, criterion, reason):
        self.add(criterion, "Not run", "The case was not reached.", (), reason)

    def add(self, criterion, verdict, result, limits, reason):
        observation = {
            "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "verdict": verdict, "evidencePointer": evidence_pointer(), "result": result,
            "limitations": ["One observation of this exact image in a virtual machine; not evidence about physical "
                            "hardware and not a milestone or release decision.", *limits],
        }
        if reason:
            observation["rationale"] = reason
        revision, dirty = repository_state()
        if dirty:
            observation["limitations"].append("The checkout had local changes on top of the source revision.")
        firmware = ", ".join(f"{Path(path).name} sha256 {digest}"
                             for path, digest in self.identity.get("firmwareFiles", {}).items())
        identity = self.identity
        receipt = {
            "schemaVersion": "1.0",
            "criterionId": criterion,
            "source": {"revision": revision},
            "subject": {"kind": "image", "identity": self.args.iso.name, "sha256": self.iso_sha256},
            "target": {
                "id": f"x86-64-qemu-{self.args.firmware}-{self.args.accel}-{self.route}", "modality": "vm",
                "configuration": f"x86_64 QEMU {identity.get('qemu', 'not started')}, "
                                 f"machine {identity.get('machine', 'not started')}, "
                                 f"accelerator {identity.get('accelerator', 'not started')}, "
                                 f"firmware {self.args.firmware} [{firmware}], {self.args.memory} MiB, 2 vCPU, "
                                 f"no network card, serial {CONSOLE}{self.disks and f', {self.disks}'}"},
            "procedure": {"id": self.procedure.name, "revision": procedure_revision(self.procedure)},
            "observation": observation,
        }
        self.receipts.append(receipt)
        print(f"{verdict}: {criterion}{f': {reason}' if reason else ''}", flush=True)
        # Also in the log, where a reviewer can read it without the artifact.
        print("RECEIPT " + json.dumps(receipt, ensure_ascii=False), flush=True)



def procedure_revision(procedure):
    digest = hashlib.sha256()
    # The tests of an installation share their steps in tests/installer/*_cases.py.
    shared = sorted((HERE.parent / "installer").glob("*_cases.py")) if procedure.parent != HERE else []
    for path in (procedure, *shared, HERE / "guest_cases.py", HERE / "serial_vm.py"):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def evidence_pointer():
    server, repository, run = (os.environ.get(name) for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY",
                                                                 "GITHUB_RUN_ID"))
    if run:
        return f"{server}/{repository}/actions/runs/{run}, attempt {os.environ.get('GITHUB_RUN_ATTEMPT', '1')}, job log"
    return "receipts.json and the console transcripts beside it"


def parse_arguments(description, argv):
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--accel", choices=("tcg", "kvm"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--memory", type=int, default=2048, metavar="MiB")
    parser.add_argument("--only", metavar="NAME[,NAME]", help="run only these scenarios")
    return parser.parse_args(argv)


def main(description, procedure, scenarios, argv=None, always=()):
    """Run each scenario. One that ends early is a failed case of its own, and the others still run."""
    args = parse_arguments(description, argv)
    names = [scenario.__name__.replace("_", "-") for scenario in scenarios]
    wanted = args.only.split(",") if args.only else names
    if unknown := set(wanted) - set(names):
        print(f"There is no {', '.join(sorted(unknown))}. The scenarios are {', '.join(names)}.", file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, stop_on_signal)
    args.out.mkdir(parents=True, exist_ok=True)
    for old in args.out.glob("*receipt*.json"):
        old.unlink()  # never leave an earlier run's evidence behind
    cases = Cases(args, Path(procedure).resolve())
    for scenario in scenarios:
        name = scenario.__name__.replace("_", "-")
        if name not in wanted and scenario not in always:
            continue
        try:
            scenario(cases)
        except VMUnavailable as error:
            cases.not_run(f"RUN/{name}", str(error))
        except (AcceleratorMismatch, OSError, SerialTimeout, KeyboardInterrupt) as error:
            cases.add(f"RUN/{name}", "Fail", "The scenario did not finish.", (), f"{type(error).__name__}: {error}")
            if isinstance(error, KeyboardInterrupt):
                break
    (args.out / "receipts.json").write_text(json.dumps(cases.receipts, indent=2, ensure_ascii=False) + "\n",
                                            encoding="utf-8")
    for receipt in cases.receipts:
        name = re.sub(r"[^a-z0-9]+", "-", receipt["criterionId"].lower())
        (args.out / f"{name}-receipt.json").write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n",
                                                       encoding="utf-8")
    verdicts = {receipt["observation"]["verdict"] for receipt in cases.receipts}
    return 1 if "Fail" in verdicts else 2 if verdicts != {"Pass"} else 0
