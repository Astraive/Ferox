#!/usr/bin/env python3
"""Rename, replace and copy disks under the live system of a Ferox image, and let ferox-plan find the chosen one again.

    python3 -B crates/ferox-installer/tests/guest/identity_in_image.py --iso ferox.iso --firmware uefi --accel kvm --out out

FEROX_PLAN names the built program, as for disks_in_image.py. Every disk is an empty file of this test.
"""

import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from disks_in_image import MADE_UP, NOT_IN_IMAGE, PLAN, do, empty, names, prepare, program_disk  # noqa: E402
from guest_cases import main  # noqa: E402
from serial_vm import Disk, SerialTimeout  # noqa: E402

LIMITS = (NOT_IN_IMAGE, MADE_UP)


def files(cases, name, count):
    directory = cases.args.out / f"{name}-images"
    shutil.rmtree(directory, ignore_errors=True)
    return [program_disk(directory), *(empty(directory / f"{number}.img") for number in range(1, count + 1))]


def choose(cases, vm, path):
    do(cases, vm, f"{PLAN} choose {path} >/tmp/note.json")
    return json.loads(cases.ask(vm, "cat /tmp/note.json"))


def check(cases, vm):
    """The answer, the exit status, and where the reviewed disk is now, without what differs between runs."""
    status, said = cases.run(vm, f"{PLAN} check /tmp/note.json 2>/dev/null")
    found = json.loads(said)
    reviewed = [alias["path"] for alias in found["aliases"] if alias["isReviewed"]]
    return {"status": status, "state": found["answer"]["state"], "why": found["answer"].get("reason"),
            "changes": found["answer"].get("changes", []), "names": [path for path in reviewed if path.count("/") == 2]}


def appears(cases, vm, serial, after=""):
    """Wait until a disk is there, and return its name."""
    for _ in range(30):
        name = cases.ask(vm, f"sudo -n udevadm settle; lsblk -dnro NAME,SERIAL | awk '$2 == \"{serial}\" {{ print $1 }}'")
        if name and name != after:
            return name
        cases.ask(vm, "sleep 1")
    raise SerialTimeout(f"no disk with the serial number {serial} appeared")


def renamed(cases):
    """The kernel lets go of two SATA disks and finds them again in the other order."""
    program, first, second = files(cases, "renamed", 2)
    with cases.boot("renamed", disks=(program, Disk(first, "sata"), Disk(second, "sata"))) as vm:
        prepare(cases, vm)
        name = names(cases, vm)
        chosen, other = name[1], name[2]
        host = {disk: cases.ask(vm, f"readlink -f /sys/block/{disk}/device | grep -o 'host[0-9]*' | head -n1") for disk in (chosen, other)}
        note = choose(cases, vm, f"/dev/{chosen}")
        again = [check(cases, vm) for _ in range(2)]
        cases.case("OSI-020/live-last-observation", "Choose a disk and look for it twice, with nothing done in between.",
                   expected="It is the same disk and the same observation, so a writer may have it.",
                   require={"again": [{"status": 0, "state": "same", "why": None, "changes": [], "names": [f"/dev/{chosen}"]}] * 2},
                   observed={"again": again}, limits=LIMITS)
        do(cases, vm, "sudo -n mkdir -p /run/example", "sudo -n mount -t tmpfs example /run/example")
        after_mount = check(cases, vm)
        cases.case("OSI-020/live-renewed-inventory", "Mount a file system in memory, and look again.",
                   expected="The disk is found, but no writer may have it until it was reviewed again.",
                   require={"status": 1, "state": "reviewAgain", "changes": ["observation"]}, observed=after_mount, limits=LIMITS)
        do(cases, vm, "sudo -n umount /run/example")

        remove = [f"echo 1 | sudo -n tee /sys/block/{disk}/device/delete >/dev/null" for disk in (chosen, other)]
        find = {disk: f"echo '- - -' | sudo -n tee /sys/class/scsi_host/{host[disk]}/scan >/dev/null" for disk in (chosen, other)}
        do(cases, vm, *remove, "sudo -n udevadm settle", find[other])
        appears(cases, vm, "ferox-disk2")
        only_name = check(cases, vm)
        holder = names(cases, vm)
        cases.case("OSI-013/live-only-the-name", "The kernel lets go of both disks and finds only the other one, under the old name.",
                   expected="The choice is void, though a disk with this name is there.",
                   require={"nameOfTheOther": chosen, "status": 1, "state": "cleared", "why": "nameOfAnother", "names": []},
                   observed={"nameOfTheOther": holder.get(2), **only_name}, limits=LIMITS)
        do(cases, vm, find[chosen])
        now = appears(cases, vm, "ferox-disk1")
        cases.case("OSI-013/live-exchanged-names", "The kernel finds the chosen disk too, now under the name of the other.",
                   expected="It is found by its serial number and has to be reviewed again.",
                   require={"serialAtReview": True, "nameNow": other, "status": 1, "state": "reviewAgain",
                            "changes": ["observation", "name", "reconnected"], "names": [f"/dev/{other}"]},
                   observed={"serialAtReview": note["keys"]["serial"].endswith("ferox-disk1"), "nameNow": now, **check(cases, vm)},
                   limits=LIMITS)


def inserted(cases):
    """A USB disk stays in, and then another one with the same serial number is in its place."""
    program, disk, spare = files(cases, "inserted", 2)
    with cases.boot("inserted", disks=(program, Disk(disk, "usb"))) as vm:
        prepare(cases, vm)
        note = choose(cases, vm, f"/dev/{names(cases, vm)[1]}")
        stays = check(cases, vm)
        cases.case("OSI-017/live-stays-in", "Choose a USB disk and look for it again.",
                   expected="It is the same insertion, and the note says that it holds only for this one.",
                   require={"status": 0, "state": "same", "reasons": ["virtualMachine", "removable"]},
                   observed={**stays, "reasons": note["scope"]["reasons"]}, limits=LIMITS)
        vm.unplug_disk(1)
        for _ in range(30):
            if 1 not in names(cases, vm):
                break
            cases.ask(vm, "sleep 1")
        gone = check(cases, vm)
        vm._qmp.execute("blockdev-add", **{"driver": "raw", "node-name": "spare", "file": {"driver": "file", "filename": str(spare)}})
        vm._qmp.execute("device_add", driver="usb-storage", id="spare", drive="spare", serial="ferox-disk1")
        vm.event("another USB disk with the same serial number plugged in")
        name = appears(cases, vm, "ferox-disk1")
        cases.case("OSI-017/live-equal-spare", "Take it out, and put another one with the same serial number, model and size in.",
                   expected="The choice is void when the disk is gone, and stays void when the other one is there.",
                   require={"gone": "gone", "status": 1, "state": "cleared", "why": "insertedAgain", "names": []},
                   observed={"gone": gone["why"], "sameName": f"/dev/{name}" == f"/dev/{note['name']}", **check(cases, vm)}, limits=LIMITS)


def without_an_id(cases):
    """QEMU gives an NVMe disk no ID of its own, so the kernel names it by the controller and its place."""
    program, disk = files(cases, "without-an-id", 1)
    with cases.boot("without-an-id", disks=(program, Disk(disk, "nvme"))) as vm:
        prepare(cases, vm)
        name = names(cases, vm)[1]
        wwid = f"cat /sys/block/{name}/wwid"
        before = cases.ask(vm, wwid)
        note = choose(cases, vm, f"/dev/{name}")
        cases.case("OSI-015/live-stays-in", "Choose an NVMe disk that has no ID of its own, and look for it again.",
                   expected="Neither the serial number of its controller nor its place is noted. It is found while it stays.",
                   require={"wwidIsAPlace": True, "keys": {}, "reasons": ["virtualMachine", "noIdentity"], "status": 0, "state": "same"},
                   observed={"wwidIsAPlace": before.startswith("nvme."), "keys": note["keys"], "reasons": note["scope"]["reasons"],
                             **check(cases, vm)}, limits=LIMITS)
        do(cases, vm, f"echo 1 | sudo -n tee /sys/class/nvme/{name.removesuffix('n1')}/device/remove >/dev/null",
           "sudo -n udevadm settle")
        gone = check(cases, vm)
        do(cases, vm, "echo 1 | sudo -n tee /sys/bus/pci/rescan >/dev/null")
        now = appears(cases, vm, "ferox-disk1")
        cases.case("OSI-015/live-place-again", "The kernel lets go of the controller and finds it again, with a disk at the same place.",
                   expected="Name, serial number and place are the same, but nobody can say that the disk is. The choice is void.",
                   require={"gone": "gone", "sameName": True, "samePlace": True, "status": 1, "state": "cleared",
                            "why": "nameOfAnother", "names": []},
                   observed={"gone": gone["why"], "sameName": now == name, "samePlace": cases.ask(vm, wwid) == before,
                             **check(cases, vm)}, limits=LIMITS)


def two_guests(cases):
    """A note from one virtual machine, read in another one whose disk has the same serial number."""
    program, disk = files(cases, "two-guests", 1)
    seen = {}
    for guest in ("first", "second"):
        with cases.boot(f"{guest}-guest", disks=(program, disk)) as vm:
            prepare(cases, vm)
            path = f"/dev/{names(cases, vm)[1]}"
            if guest == "first":
                note = choose(cases, vm, path)
                seen["first"] = check(cases, vm)["state"]
            else:
                do(cases, vm, f"printf %s '{json.dumps(note, separators=(',', ':'))}' >/tmp/note.json")
                seen["second"] = check(cases, vm)
                seen["sameSerial"] = note["keys"] == choose(cases, vm, path)["keys"]
    cases.case("OSI-018/live-second-guest", "Choose a disk in one virtual machine, and take the note to a second one, whose disk has the "
               "same serial number.", expected="The note holds only for the first one, and says so.",
               require={"scope": {"state": "thisStart", "reasons": ["virtualMachine"]}, "first": "same", "sameSerial": True,
                        "second": {"status": 1, "state": "cleared", "why": "otherStart", "changes": [], "names": []}},
               observed={"scope": note["scope"], **seen}, limits=LIMITS)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [renamed, inserted, without_an_id, two_guests]))
