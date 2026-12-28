#!/usr/bin/env python3
"""Run feroxd as a systemd service in the live system of a Ferox image, and ask it with feroxctl as two users.

    python3 -B crates/ferox-daemon/tests/guest/daemon_in_image.py --iso ferox.iso --firmware uefi --accel kvm --out out

The environment variable PROGRAMS names the directory with the built feroxctl and feroxd. They are not part of the image: a
second, read-only disk has them and the unit. The root that is changed is a directory for tests.
Needs QEMU, its firmware and mkfs.ext4.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests/boot"))

from guest_cases import main  # noqa: E402

UNIT = Path(__file__).resolve().parents[2] / "systemd/feroxd.service"
VOLUME, MOUNT, FIXTURE = "FEROXD", "/run/feroxd-disk", "/srv/ferox-fixture"
LIMITS = ("The programs came from a second disk. The image does not have them.",
          "The changed root is a directory for tests. No package manager was used.")
RECORDS = "/var/log/ferox/operations"


def set_up(cases, vm):
    cases.log_in(vm)
    cases.ask(vm, f"sudo -n mkdir {MOUNT} && sudo -n mount -o ro /dev/disk/by-label/{VOLUME} {MOUNT}")
    cases.ask(vm, f"sudo -n install -m 755 {MOUNT}/feroxctl {MOUNT}/feroxd /usr/bin/")
    cases.ask(vm, f"sudo -n install -m 644 {MOUNT}/feroxd.service /etc/systemd/system/")
    cases.ask(vm, f"sudo -n mkdir -p {FIXTURE}/available {FIXTURE}/installed /etc/systemd/system/feroxd.service.d")
    cases.ask(vm, f"sudo -n touch {FIXTURE}/available/{{jq@1,nano@1,oniguruma@1}}")
    cases.ask(vm, "printf '[Service]\\nExecStart=\\nExecStart=/usr/bin/feroxd --fixture %s\\n' " + FIXTURE
              + " | sudo -n tee /etc/systemd/system/feroxd.service.d/fixture.conf >/dev/null; sudo -n systemctl daemon-reload")


def installed(cases, vm) -> str:
    return " ".join(cases.ask(vm, f"ls {FIXTURE}/installed").split())


def preview(cases, vm, *names: str) -> str:
    said = cases.ask(vm, f"feroxctl preview --root fixture --install {' '.join(names)} --json")
    return json.loads(said)["fingerprint"]


def without_free_space(cases, vm, options: str = "") -> dict:
    status = json.loads(cases.ask(vm, f"feroxctl {options} status --json"))
    status["storage"]["value"].pop("availableBytes")
    return status


# What the daemon itself has open and listens on, and what is open in its network. It has a network of its own, so the
# lists of the live system do not show it.
LISTENS = r"""for link in /proc/$1/fd/*; do
  node=$(readlink "$link" | sed -n 's/^socket:\[\(.*\)\]$/\1/p')
  awk -v node="${node:-none}" '$7 == node && $4 == "00010000" { print $8 }' /proc/$1/net/unix
done"""
NETWORK = "cat /proc/$1/net/tcp /proc/$1/net/tcp6 /proc/$1/net/udp /proc/$1/net/udp6 | grep -vc local_address"


def service(cases, vm):
    alone = without_free_space(cases, vm)
    started, said = cases.run(vm, "systemd-analyze verify /etc/systemd/system/feroxd.service && sudo -n systemctl start feroxd")
    pid = cases.ask(vm, "systemctl show --value --property MainPID feroxd")
    cases.case("CORE-014/service", "Start the unit, and ask for the status as the user live, with the daemon and without it.",
               expected="systemd says that it is ready, it listens on one Unix socket and has no network socket, and both "
                        "statuses are the same but for the free space.",
               require={"start": [0, ""], "state": "active", "socket": "666 root /run/ferox/feroxd.sock", "sameStatus": True,
                        "listens": "/run/ferox/feroxd.sock", "networkSockets": "0"},
               observed={"start": [started, said], "state": cases.ask(vm, "systemctl is-active feroxd"),
                         "socket": cases.ask(vm, "stat -c '%a %U %n' /run/ferox/feroxd.sock"),
                         "sameStatus": without_free_space(cases, vm) == alone,
                         "listens": cases.ask(vm, f"sudo -n sh {MOUNT}/listens {pid}"),
                         "networkSockets": cases.ask(vm, f"sudo -n sh {MOUNT}/network {pid}")},
               limits=LIMITS)


def callers(cases, vm):
    plan = preview(cases, vm, "jq")
    refused, said = cases.run(vm, f"feroxctl approve {plan} --allow package")
    untouched = {"installed": installed(cases, vm), "records": cases.ask(vm, f"sudo -n ls {RECORDS} 2>/dev/null | wc -l")}
    other, other_said = cases.run(vm, f"sudo -n feroxctl approve sha256:{'0' * 64} --allow package")
    done = json.loads(cases.ask(vm, f"sudo -n feroxctl approve {plan} --allow package --json"))
    again, again_said = cases.run(vm, f"sudo -n feroxctl approve {plan} --allow package")
    cases.case("CORE-006/callers", "The user live asks for a plan and says yes to it. Then root says yes to another plan, to this "
               "one, and to it again.",
               expected="Only the yes of root to this plan is carried out, once. Before it nothing is written.",
               require={"live": [1, "feroxctl: only root may say yes to a plan; you are the user 1000"],
                        "untouched": {"installed": "", "records": "0"},
                        "otherPlan": [1, "feroxctl: no such plan is waiting for a yes; ask for a new one"],
                        "stage": "committed", "asked": 1000, "approved": 0, "installed": "jq@1", "recordMode": "600 root",
                        "again": [1, "feroxctl: no such plan is waiting for a yes; ask for a new one"]},
               observed={"live": [refused, said], "untouched": untouched, "otherPlan": [other, other_said],
                         "stage": done["entry"]["stage"], "asked": done["requester"]["uid"], "approved": done["approver"]["uid"],
                         "installed": installed(cases, vm), "again": [again, again_said],
                         "recordMode": cases.ask(vm, f"sudo -n stat -c '%a %U' {RECORDS}/{done['entry']['operation']}.json")},
               limits=LIMITS)


def killed(cases, vm):
    pipe = f"{FIXTURE}/available/oniguruma@1"
    cases.ask(vm, f"sudo -n rm {pipe}; sudo -n mkfifo {pipe}")
    plan = preview(cases, vm, "nano", "oniguruma")
    cases.ask(vm, f"(sudo -n feroxctl approve {plan} --allow package >/tmp/approve 2>&1 &)")
    cases.ask(vm, f"timeout 20 bash -c 'until test -e {FIXTURE}/installed/nano@1; do sleep 0.1; done'")
    first = cases.ask(vm, "systemctl show --value --property MainPID feroxd")
    cases.ask(vm, "sudo -n systemctl kill --signal KILL feroxd")
    cases.ask(vm, f"timeout 20 bash -c 'until test \"$(systemctl show --value -p MainPID feroxd)\" != {first} "
                  "&& systemctl is-active --quiet feroxd; do sleep 0.1; done'")
    history = json.loads(cases.ask(vm, "feroxctl history --json"))["entries"]
    lost = next(entry for entry in history if entry["stage"] == "open")["operation"]
    # The old lock of the package manager, which a person has to take away.
    lock = cases.run(vm, f"sudo -n rm {FIXTURE}/lock {pipe} && sudo -n touch {pipe}")[0]
    frozen, frozen_said = cases.run(vm, f"sudo -n feroxctl approve {preview(cases, vm, 'oniguruma')} --allow package")
    print(cases.ask(vm, f"feroxctl history {lost}"), flush=True)
    refused = cases.run(vm, f"feroxctl reconcile {lost} --note mine")[0]
    looked = json.loads(cases.ask(vm, f"sudo -n feroxctl reconcile {lost} --note 'only nano is there' --json"))
    done = json.loads(cases.ask(vm, f"sudo -n feroxctl approve {preview(cases, vm, 'oniguruma')} --allow package --json"))
    cases.case("CORE-014/killed", "Kill the daemon after the first of two packages, let systemd start it again, and look at the "
               "root as root.",
               expected="The new daemon names the lost operation and continues nothing. The root takes no change until root has "
                        "given it back, and then it does.",
               require={"operations": 2, "clientSaysSo": "1", "named": "1", "lockWasLeft": 0, "frozen": [1, True],
                        "liveReconciles": 1, "stage": "reconciled", "observed": ["nano"], "next": "committed",
                        "installed": "jq@1 nano@1 oniguruma@1"},
               observed={"operations": len(history), "clientSaysSo": cases.ask(vm, "grep -c 'feroxctl history' /tmp/approve"),
                         "named": cases.ask(vm, f"sudo -n journalctl -b -o cat -u feroxd | grep -c '^feroxd: operation {lost} left'"),
                         "lockWasLeft": lock, "frozen": [frozen, f"operation {lost} left `fixture`" in frozen_said],
                         "liveReconciles": refused, "stage": looked["entry"]["stage"],
                         "observed": [effect["subject"] for effect in looked["observed"]], "next": done["entry"]["stage"],
                         "installed": installed(cases, vm)},
               limits=(*LIMITS, "A killed process, not a power cut."))


def stopped(cases, vm):
    cases.ask(vm, "sudo -n systemctl stop feroxd")
    status, said = cases.run(vm, "feroxctl history")
    cases.case("CORE-009/without-daemon", "Stop the unit, and ask for the status and the history.",
               expected="It ends well and takes its socket away. The status works as before, and the history says what is missing.",
               require={"result": "success", "socket": "0", "status": 0, "history": [1, True]},
               observed={"result": cases.ask(vm, "systemctl show --value --property Result feroxd"),
                         "socket": cases.ask(vm, "ls /run/ferox | grep -c sock$"),
                         "status": cases.run(vm, "feroxctl status")[0], "history": [status, "feroxd does not run" in said]},
               limits=LIMITS)


def live(cases):
    with tempfile.TemporaryDirectory() as directory:
        tree, volume = Path(directory, "tree"), Path(directory, "feroxd.img")
        tree.mkdir()
        for file in (Path(os.environ["PROGRAMS"], "feroxctl"), Path(os.environ["PROGRAMS"], "feroxd"), UNIT):
            shutil.copy(file, tree)
        (tree / "listens").write_text(LISTENS + "\n", encoding="utf-8")
        (tree / "network").write_text(NETWORK + "\n", encoding="utf-8")
        subprocess.run(["mkfs.ext4", "-q", "-L", VOLUME, "-d", tree, volume, "128M"], check=True)
        with cases.boot("feroxd", disks=(volume,)) as vm:
            set_up(cases, vm)
            for step in (service, callers, killed, stopped):
                step(cases, vm)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [live]))
