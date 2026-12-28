#!/usr/bin/env python3
"""Look at the live system as a whole: its virtual mounts, a person's checks by hand, its layers, and what a failed start leaves.

One session makes a change that only its memory layer may hold. A fresh start must not have it, and the ISO must stay as it is.
Two more starts go wrong on purpose, one in the initramfs and one before its login. Each start gives a bounded diagnostic record,
boot-diagnostic.json, beside its transcript.
"""
import json
from pathlib import Path
import re
import secrets
import shlex
import sys

import boot_diagnostic
from boot_test import repository_state
from early_mounts_test import FAULT, READY, MountLab
from guest_cases import main
from live_root_test import DIRECT, having, record
from live_state_test import BASE, LOWER, UPPER, identity, leftovers, plant
from media_fault_test import note_route
from serial_vm import sha256

from ferox_image import live_state, virtual_mounts  # the tests above have made them available

ROOT = Path(__file__).resolve().parents[2]
POLICY = virtual_mounts.decode((ROOT / "image/virtual-mounts.json").read_bytes())
GUIDE = ROOT / "docs/guides/manual-base-inspection.md"
CHECKS = {  # what each command of the guide has to say
    "cat /etc/os-release": r"^ID=ferox$",
    "uname -srm": r"^Linux \S+ x86_64$",
    "id": r"^uid=1000\(live\) ",
    "findmnt /": r"^/ +\S+ +overlay ",
    "df -h /": r"^\S+ +256M .* /$",
    "lsblk": r"^loop0 .* loop +/run/archiso/airootfs$",
    "free -m": r"^Mem: +\d+",
    "ps -e": r"^ +1 .* systemd$",
    "systemctl list-units --type=service --state=running --no-pager": r"^ *systemd-logind\.service +loaded active running ",
    "systemctl list-units --failed --no-pager": r"^0 loaded units listed\.",
    "systemctl get-default": r"^multi-user\.target$",
    "pacman -Q": r"^linux \d",
    "ip -br link": r"^lo ",
    "timedatectl status": r"^ *System clock synchronized: no$",
}
OPTIONAL = re.compile(r"ferox|scud|glint")
REDUCED = "/tmp/ferox-reduced"
ABSENT = "lsblk"
WHOLE = ("The record says how far this start came. It is no statement about another one.",)


def guide() -> list[str]:
    """The commands of the guide's table, in its order."""
    return re.findall(r"^\| [^|]+ \| `([^`]+)` \|", GUIDE.read_text(encoding="utf-8"), re.MULTILINE)


def diagnosed(cases, name: str) -> dict:
    """The diagnostic record of a start that has ended."""
    out = cases.args.out / name
    row = boot_diagnostic.diagnose(
        (out / "transcript.jsonl").read_bytes(), artifact={"name": cases.args.iso.name, "sha256": cases.iso_sha256},
        target=f"x86-64-qemu-{cases.args.firmware}-{cases.args.accel}-{cases.route}", source=repository_state()[0],
        private=boot_diagnostic.private(cases.args.out, cases.args.iso))
    (out / "boot-diagnostic.json").write_text(json.dumps(row, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return row


def short(row: dict) -> dict:
    return {name: row[name] for name in ("classification", "cause", "lastVerifiedStage", "nextStage", "failure", "capture")} | {
        "excerptLines": len(row["excerpt"]), "lastLine": row["excerpt"][-1]["text"] if row["excerpt"] else None}


def mounts(cases, vm):
    report = cases.ask(vm, "cat /proc/self/mountinfo")
    seen, found = virtual_mounts.check(POLICY, report)
    cases.case("SYS-009/expected-mounts", "Read the mounts of the running system and compare them with image/virtual-mounts.json.",
               expected="Exactly the listed virtual mounts, with every essential one, apart from the storage.",
               require={"usable": True, "problems": []},
               observed={"usable": seen["usable"], "problems": [str(problem) for problem in found], "virtual": seen["virtual"],
                         "storageApart": seen["storage"]})
    essential = [place for place, entry in POLICY.mounts.items() if entry["essential"]]
    without = {}
    for place in essential:
        less = "\n".join(line for line in report.splitlines() if line.split()[4] != place)
        seen, found = virtual_mounts.check(POLICY, less)
        without[place] = [seen["usable"], *(f"{problem.code} {problem.path}" for problem in found)]
    cases.case("SYS-009/entry-removed", "Take one essential entry at a time out of the same report.",
               expected="Each report is refused, and names what is missing.",
               require={"without": {place: [False, f"missing-mount {place}"] for place in essential}}, observed={"without": without},
               limits=("The report was changed on the machine that runs the test. SYS-009/missing-mount takes one away in a guest.",))


def answers(cases, vm, prefix="") -> dict[str, dict]:
    """What each command of the guide says. A tool that is absent has the status 127."""
    result = {}
    for command in guide():
        status, output = cases.run(vm, f"{prefix}{shlex.quote(command)}" if prefix else command)
        said = re.search(CHECKS.get(command, r"$^"), output, re.MULTILINE)
        result[command] = {"status": status, "lines": len(output.splitlines()), "line": (said[0] if said else output[-120:]).strip()[:120], "asWritten": said is not None}
    return result


def by_hand(cases, vm):
    changed = f"sudo find {UPPER} /home /etc /var/lib -newer /run/ferox-before ! -type d ! -path '{UPPER}/var/log/*' 2>/dev/null"
    cases.ask(vm, "sudo touch /run/ferox-before; sleep 1")
    seen = answers(cases, vm)
    left = cases.ask(vm, changed, 120).split()
    programs = sorted({command.split()[0] for command in guide()})
    owners = {name: cases.ask(vm, f"pacman -Qqo $(type -P {name}) 2>/dev/null") for name in programs}
    cases.case("SYS-013/native-checks", "Type every command of docs/guides/manual-base-inspection.md at the serial console, as the live user, without a network card.",
               expected="Each answers as the guide says, with the base's own tools, and nothing is changed.",
               require={"commands": len(CHECKS), "failed": [], "changedFiles": [], "ofFeroxScudOrGlint": [], "withoutPackage": [], "interfaces": ["lo"],
                        "defaultTarget": "multi-user.target", "desktopSessions": []},
               observed={"commands": len(seen), "failed": [name for name, row in seen.items() if row["status"] or not row["asWritten"]], "answers": seen,
                         "changedFiles": left, "ofFeroxScudOrGlint": [name for name in programs if OPTIONAL.search(name + owners[name])], "packages": owners,
                         "withoutPackage": [name for name, owner in owners.items() if not owner],
                         "interfaces": [line.split()[0] for line in cases.ask(vm, "ip -br link").splitlines()],
                         "defaultTarget": cases.ask(vm, "systemctl get-default"),
                         "desktopSessions": cases.ask(vm, "ls -A /usr/share/xsessions /usr/share/wayland-sessions 2>/dev/null").split()})
    # A shell that finds only the tools of the guide, without one of them. The system itself stays whole.
    links = " ".join(f"$(type -P {name})" for name in programs if name != ABSENT)
    cases.ask(vm, f"mkdir {REDUCED} && ln -s {links} {REDUCED}/")
    reduced = answers(cases, vm, f"env -i PATH={REDUCED} SYSTEMD_COLORS=0 /usr/bin/bash --noprofile --norc -c ")
    cases.ask(vm, f"rm -r {REDUCED}")
    cases.case("SYS-013/reduced-shell", f"Type the same in a shell that finds every tool of the guide but {ABSENT}.",
               expected="The check without its tool fails visibly, and the others still answer.",
               require={"failed": [ABSENT], "status": 127, "said": f"bash: line 1: {ABSENT}: command not found"},
               observed={"failed": [name for name, row in reduced.items() if row["status"] or not row["asWritten"]],
                         "status": reduced[ABSENT]["status"], "said": reduced[ABSENT]["line"]},
               limits=("The reduced shell is a directory of links in the guest's memory. The image was not changed.",))


def layers(cases, vm) -> dict:
    """Where changes go, and whether anything of the medium can be written."""
    seen, found = live_state.check_layers(cases.ask(vm, "cat /proc/mounts"))
    refused = {}
    for place in (LOWER, "/run/archiso/bootmnt"):
        status, output = cases.run(vm, f"sudo touch {place}/ferox-marker")
        refused[place] = bool(status) and "Read-only file system" in output
    return {"problems": [str(problem) for problem in found], "changesGoTo": seen.get("changes", {}).get("type"), "mediumRefusesWrites": refused,
            "storeOptions": [word for word in cases.ask(vm, "cat /proc/cmdline").split() if word.startswith("cow_")],
            "record": having(record(cases.ask(vm, "cat /run/initramfs/live-root")), "root: ")}


KEPT = {"problems": [], "changesGoTo": "tmpfs", "mediumRefusesWrites": {LOWER: True, "/run/archiso/bootmnt": True}, "storeOptions": []}


def one_session(cases):
    marker = f"ferox-sentinel-{secrets.token_hex(8)}"
    with cases.boot("session") as vm:
        cases.log_in(vm)
        note_route(vm)
        mounts(cases, vm)
        by_hand(cases, vm)
        first = layers(cases, vm)
        base, who = cases.ask(vm, f"sha256sum <{BASE}", 180), identity(cases, vm)
        planted = plant(cases, vm, marker)
        in_layer = cases.ask(vm, f"sudo find {UPPER} -name {marker} | wc -l")
        in_base = cases.ask(vm, f"sudo find {LOWER} -name '{marker[:14]}*' | wc -l", 180)
        unchanged = cases.ask(vm, f"sha256sum <{BASE}", 180) == base
        vm.settle()
        vm.send("sudo poweroff\r")
        vm.wait_exit(120 * cases.slow)
    between = sha256(cases.args.iso)
    with cases.boot("fresh") as vm:
        cases.log_in(vm)
        note_route(vm)
        after, second = leftovers(cases, vm, marker), layers(cases, vm)
        found = cases.ask(vm, f"sudo find / -xdev -name '{marker[:14]}*' | wc -l", 180)
        again, now = cases.ask(vm, f"sha256sum <{BASE}", 180), identity(cases, vm)
    digests = {"isoBetween": between == cases.iso_sha256, "isoAfterwards": sha256(cases.args.iso) == cases.iso_sha256}
    cases.case("SYS-015/written-layer", "Leave an empty marker in seven places of the running system and one line in its log, and look for it in the memory layer and in the image.",
               expected="The marker is in the memory layer only. The medium and the root on it refuse every write.",
               require={**KEPT, "planted": 7, "logged": 1, "inTheLayer": True, "inTheImage": "0", "packedRootUnchanged": True, "isoBetween": True},
               observed={**first, "planted": len(planted["places"]), "logged": planted["logged"], "inTheLayer": int(in_layer) > 0,
                         "filesInTheLayer": int(in_layer), "inTheImage": in_base, "packedRootUnchanged": unchanged, **digests})
    cases.case("SYS-015/fresh-start", "Power the system off, start the same ISO again without any option, and look for the marker.",
               expected="Nothing of the session before, the same ISO, and still no place that would keep a change.",
               require={**KEPT, "places": [], "logged": 0, "anywhere": "0", "otherStart": True, "samePackedRoot": True, "isoBetween": True, "isoAfterwards": True},
               observed={**second, **after, "anywhere": found, "otherStart": all(one != other for one, other in zip(who, now)), "samePackedRoot": again == base,
                         **digests, "isoSha256": cases.iso_sha256},
               limits=("The IDs were compared and are not recorded.", "A store that keeps changes is planned for a later milestone. None was offered here."))
    row = diagnosed(cases, "session")
    cases.case("SYS-014/usable-shell", "Make the diagnostic record of the first start.", expected="No failure, and every stage verified.",
               require={"classification": "usable-shell", "cause": None, "lastVerifiedStage": "answer", "nextStage": None, "failure": None},
               observed=short(row), limits=WHOLE)


def missing_mount(cases):
    """Without /sys there is no search, no root and no login."""
    with MountLab(cases) as lab:
        with lab.start("missing-mount", **lab.faulty("umount /sys/firmware/efi/efivars 2>/dev/null; umount /sys")) as vm:
            seen = lab.stopped(vm)
            said = vm.text()
            unchanged = lab.unchanged()
        reason = "nothing is mounted at /sys, and udev and the search for the medium find the devices there"
        cases.case("SYS-009/missing-mount", "Take /sys away right after /init has mounted it.",
                   expected="The start stops at once and names the mount. It never becomes a system that somebody could take for a usable one.",
                   require={"stop": "mounts: missing-mount", "reason": f"STOP at mounts: missing-mount: {reason}", "declaredReady": False, "handovers": 0,
                            "mounted": [], "loginShown": False, **unchanged},
                   observed={**seen, "reason": having(seen["record"], "STOP"), "declaredReady": having(seen["record"], READY) is not None,
                             "loginShown": "[live@ferox" in said or "login: " in said, **unchanged}, limits=FAULT)
        row = diagnosed(cases, "missing-mount")
        cases.case("SYS-014/early-mount", "Make the diagnostic record of that start.", expected="An early failure, and no stage of the medium or the root.",
                   require={"classification": "early-mount-failed", "cause": "guest", "stage": "early-userspace", "nextStage": "firmware-route"},
                   observed={**short(row), "stage": row["failure"] and row["failure"]["stage"]}, limits=(*FAULT, "Because no firmware route was seen, the "
                                                                                                    "last verified stage is the launch."))
        with lab.start("store-asked", f"cow_label={lab.uuid} cow_persistent=P", iso=lab.iso) as vm:
            cases.log_in(vm)
            seen = layers(cases, vm)
            lines = record(cases.ask(vm, "cat /run/initramfs/live-root"))
        cases.case("SYS-015/no-store", "Ask on the kernel's command line for a store that would keep changes, with Archiso's own options.",
                   expected="The system says that they have no effect, and changes still go to memory.",
                   require={**KEPT, "storeOptions": [f"cow_label={lab.uuid}", "cow_persistent=P"], "said": 2, "witnessUnchanged": True},
                   observed={**seen, "said": sum(line.startswith("options: cow_") and line.endswith("has no effect") for line in lines), **lab.unchanged()}, limits=DIRECT)
    cases.route = "optical"


def silent_console(cases):
    """Stop listening when the live root has greeted, which is some seconds before its shell."""
    with cases.boot("silent-console") as vm:
        vm.expect(r"Welcome to (?!GRUB)(?![^\n]*initramfs)[^\n]+!", 300 * cases.slow)
        note_route(vm)
    row = diagnosed(cases, "silent-console")
    cases.case("SYS-014/console-timeout", "End the observation of a start when its root has greeted, before a shell shows.",
               expected="The root started, nothing failed, and the shell stays unverified.",
               require={"classification": "console-timeout", "cause": "observation", "lastVerifiedStage": "target-init", "nextStage": "shell-prompt", "failure": None},
               observed=short(row), limits=(*WHOLE, "The time was made short on purpose. The guest was healthy."))


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [one_session, missing_mount, silent_console]))
