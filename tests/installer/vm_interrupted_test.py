#!/usr/bin/env python3
"""Stop an installation in each of its steps, by a power cut and by a signal, look at what is left, and install again.

    python3 -B tests/installer/vm_interrupted_test.py --iso ISO --firmware bios --accel kvm --memory 3072 --out OUT

The cut follows the line that the installer prints for a step. The disk then holds only what the guest had flushed.
"""
from pathlib import Path
import re
import secrets
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "tests/boot"), str(HERE)]

from disk_contents import fingerprint  # noqa: E402
from guest_cases import main  # noqa: E402
from install_cases import (FINISHED, HEALTHY, PROCESS, STAGES, UNFINISHED, Installer, blank, log_in, slug, start,  # noqa: E402
                           stopped_at, what_starts)  # noqa: E402
from serial_vm import ROOT_PROMPT, SerialTimeout, sha256  # noqa: E402

AFTER = "after the last step"
SAME = r"^(ferox-installation|image|disk|layout|settings)\b"  # the lines of the record that do not name this one disk


def sentinel(cases):
    path = cases.args.out / "sentinel.img"
    path.write_bytes(secrets.token_bytes(64 * 1024 ** 2))
    return path, sha256(path)


def power_cuts(cases):
    other, before = sentinel(cases)
    left, cases.passwords = {}, {}
    for stage, delay in {**STAGES, AFTER: 0}.items():
        target = blank(cases.args.out / f"cut-{slug(stage)}.img")
        with cases.boot(f"cut-{slug(stage)}", disks=(target, other), lossy=True) as vm:
            here = Installer(cases, vm)
            vm.settle()
            vm.send(here.command("/dev/vda") + "\r")
            line = FINISHED if stage == AFTER else rf"^==> {re.escape(stage)}[^\n]*\n"
            if UNFINISHED in vm.cut_at(f"{line}|{re.escape(UNFINISHED)}", 600 * cases.slow, delay)[0]:
                raise SerialTimeout(f"the installation stopped before {stage!r}: {vm.text()[-1500:]}")
        starts, screen = what_starts(cases, target, f"start-{slug(stage)}")
        left[stage] = target
        wanted = ["a login"] if stage == AFTER else ["the note that the installation did not finish", "no system", "grub rescue> ", "grub> "]
        cases.case(f"INS-013/cut-{slug(stage)}", f"Cut the power {stage if stage == AFTER else f'in the step {stage!r}'}, and start the disk alone.",
                   expected="The system starts." if stage == AFTER else "Nothing starts that looks like a finished system.",
                   require={"asExpected": True, "otherDiskUnchanged": True},
                   observed={"asExpected": starts in wanted, "starts": starts, "screen": screen, "events": vm.events,
                             "otherDiskUnchanged": sha256(other) == before})
        print(f"{target.name}: {target.stat().st_blocks * 512 // 1024 ** 2} MiB", flush=True)
    finished = left.pop(AFTER)

    # One live system with all the disks: what it says about each, and a new installation without any other step.
    stages, seen, records = list(left), {}, {}
    finished_before = fingerprint(finished)
    with cases.boot("again", disks=(*left.values(), finished)) as vm:
        here = Installer(cases, vm)
        for number, stage in enumerate(stages):
            disk = f"/dev/vd{chr(ord('a') + number)}"
            preview = here.ask(f"ferox-install --disk {disk}", 120)
            result = here.install(disk)
            seen[stage] = {"preview": [line.strip() for line in preview.splitlines() if line.startswith("      ")][:3],
                           "recognised": "an unfinished installation of Ferox" in preview, "status": result["status"],
                           "finished": bool(re.search(FINISHED, result["output"])), "left": result["left"]}
        last = f"/dev/vd{chr(ord('a') + len(stages))}"
        preview = here.ask(f"ferox-install --disk {last}", 120)
        # The installation makes the plan twice and compares, so on a real machine too the same state has to give the same text.
        plans = here.ask(f"for n in $(seq 20); do ferox-install --disk {last} --print-plan 2>/dev/null; done | grep '^now' | sort | uniq -c", 600)
        cases.case("INS-013/finished-is-recognised", "Preview the disk whose power was cut after the last step.",
                   expected="It is called an installed Ferox, not an unfinished one.",
                   require={"named": True, "unfinished": False},
                   observed={"named": "holds Ferox Linux" in preview, "unfinished": "unfinished" in preview,
                             "said": [line.strip() for line in preview.splitlines() if line.startswith("      ")] or preview.splitlines()[-5:]})
        cases.case("INS-005/same-plan", "Make the plan for that disk twenty times in a row.", expected="Each says the same about the disk.",
                   require={"different": [], "lines": True},
                   observed={"different": [line.strip() for line in plans.splitlines() if line.split()[0] != "20"], "lines": len(plans.splitlines()) > 20})
        here.power_off()
    cases.case("INS-007/installed-ferox", "Compare the disk with the installed Ferox with what it held before that preview.",
               expected="The digests agree.", require={"unchanged": True}, observed={"unchanged": fingerprint(finished) == finished_before})
    for stage in stages:
        if seen[stage]["finished"]:
            with start(cases, left[stage], f"second-{slug(stage)}") as vm:
                seen[stage]["starts"] = log_in(cases, vm, here.password)
                records[stage] = [line for line in vm.run("cat /var/lib/ferox/installation", ROOT_PROMPT, 60 * cases.slow)[1].splitlines()
                                  if re.search(SAME, line)]
        # A cut before the new partition table was flushed leaves the disk as it was, here blank. That is no lie either.
        early = stage in ("Partitioning", "Making filesystems") and not seen[stage]["recognised"]
        cases.case(f"INS-013/again-{slug(stage)}", f"Preview the disk that was cut in the step {stage!r}, install again, and start it.",
                   expected="The preview names an unfinished installation, and the second one gives a system like the first.",
                   require={"recognisedOrBlank": True, "status": 0, "finished": True, "left": [], "starts": HEALTHY, "sameRecord": True},
                   observed={**seen[stage], "recognisedOrBlank": seen[stage]["recognised"] or (
                       early and any("only zeros" in line for line in seen[stage]["preview"])),
                             "sameRecord": bool(records.get(stage)) and records[stage] == records.get(stages[0])})
        left[stage].unlink()
    finished.unlink()
    other.unlink()


def signals(cases):
    other, before = sentinel(cases)
    target = blank(cases.args.out / "target.img")
    with cases.boot("signals", disks=(target, other)) as vm:
        here = Installer(cases, vm)
        # Four steps take less time than a person needs to press a key. One command of each waits here before it starts.
        here.ask(r"""mkdir -p /run/slow
printf '%s\n' '#!/bin/sh' 'sleep 3' 'exec /usr/bin/mkfs.fat "$@"' >/run/slow/mkfs.fat
printf '%s\n' '#!/bin/sh' 'case "$*" in *" snapshot "*) sleep 3;; esac' 'exec /usr/bin/btrfs "$@"' >/run/slow/btrfs
printf '%s\n' '#!/bin/sh' 'sleep 3' 'exec /usr/bin/systemd-id128 "$@"' >/run/slow/systemd-id128
printf '%s\n' '#!/bin/sh' 'case "$*" in *.snapshots*) ;; *) sleep 3;; esac' 'exec /usr/bin/mv "$@"' >/run/slow/mv
chmod +x /run/slow/*""")
        command = f"PATH=/run/slow:$PATH {here.command('/dev/vda')}"
        for stage, delay in STAGES.items():
            for way in ("Ctrl-C", "SIGTERM"):
                vm.settle()
                if way == "SIGTERM":
                    # A second process waits for the line, since this console belongs to the installer.
                    here.ask(f"rm -f /tmp/log; (until grep -qs '==> {stage}' /tmp/log; do sleep 0.05; done; sleep {delay}; "
                             f"pkill -TERM --oldest --full {PROCESS}) >/dev/null 2>&1 & disown")
                    vm.settle()
                    vm.send(f"{command} > >(tee /tmp/log) 2>&1; s=$?; sleep 1; echo \"ended with $s.\"\r")
                else:
                    vm.send(f"{command}; echo \"ended with $?.\"\r")
                    vm.expect(rf"^==> {re.escape(stage)}[^\n]*\n", 600 * cases.slow, consume=False)
                    time.sleep(delay)
                    vm.send("\x03")
                # Ctrl-C can end the whole line in the shell, too.
                if way == "Ctrl-C":
                    end = vm.expect(r"([\s\S]*You can run ferox-install on it again\.\n)", 300 * cases.slow)[1]
                    vm.expect(ROOT_PROMPT, 60)
                    status = "130"
                else:
                    match = vm.expect(r"([\s\S]*)^ended with (\d+)\.\n", 600 * cases.slow)
                    vm.expect(ROOT_PROMPT, 60)
                    end, status = match[1], match[2]
                cases.case(f"INS-013/{way.lower()}-{slug(stage)}", f"Stop the installation in the step {stage!r} with {way}.",
                           expected="It says that the disk is not a usable system and where it stopped, and leaves nothing mounted.",
                           require={"saysUnfinished": True, "saysInstalled": False, "stage": True, "left": "0"},
                           observed={"saysUnfinished": UNFINISHED in end, "saysInstalled": "Ferox is installed" in end, "status": status,
                                     "stage": (stopped_at(end) or "").startswith(stage), "stoppedAt": stopped_at(end),
                                     "left": here.ask("grep -c /run/ferox-install /proc/mounts")})
        result = here.install("/dev/vda")
        here.power_off()
    with start(cases, target, "after-signals") as vm:
        starts = log_in(cases, vm, here.password)
    cases.case("INS-013/after-signals", "After all these stops, install onto the same disk once more, and start it.",
               expected="It works without extra steps, and the other disk never changed.",
               require={"status": 0, "starts": HEALTHY, "otherDiskUnchanged": True},
               observed={"status": result["status"], "starts": starts, "otherDiskUnchanged": sha256(other) == before})
    target.unlink()
    other.unlink()


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [power_cuts, signals]))
