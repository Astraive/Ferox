#!/usr/bin/env python3
"""Run ferox-plan in the live system of a Ferox image, on disks of several kinds, and compare it with the system's own tools.

    python3 -B crates/ferox-installer/tests/guest/disks_in_image.py --iso ferox.iso --firmware uefi --accel kvm --out out

The environment variable FEROX_PLAN names the built program. It is not part of the image: a disk of its own has it.
Every disk is an empty file of this test. Needs QEMU, its firmware and mkfs.ext4.
"""

import base64
import gzip
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests/boot"))

from guest_cases import main  # noqa: E402
from serial_vm import Disk  # noqa: E402

VOLUME, MOUNT = "FEROXPLAN", "/run/ferox-plan"
MIB = 1 << 20
NOT_IN_IMAGE = "The program came from a disk of its own. The image does not have it."
MADE_UP = "The disks are empty files of the test, and their serial numbers are made up."
PLAN = f"sudo -n {MOUNT}/ferox-plan"


def empty(path, size=256 * MIB):
    with path.open("wb") as image:
        image.truncate(size)
    return path


def program_disk(directory):
    """A disk with the program on it."""
    tree, volume = directory / "tree", directory / "program.img"
    tree.mkdir(parents=True)
    shutil.copy(os.environ["FEROX_PLAN"], tree / "ferox-plan")
    subprocess.run(["mkfs.ext4", "-q", "-L", VOLUME, "-d", tree, volume, "64M"], check=True)
    return volume


def prepare(cases, vm):
    cases.log_in(vm)
    cases.ask(vm, f"sudo -n mkdir {MOUNT} && sudo -n mount -o ro /dev/disk/by-label/{VOLUME} {MOUNT}")


def names(cases, vm):
    """The name in the guest of each disk, by the number that the test gave it."""
    rows = [line.split() for line in cases.ask(vm, "lsblk -dnro NAME,SERIAL").splitlines()]
    return {int(row[1].removeprefix("ferox-disk")): row[0] for row in rows if len(row) == 2 and row[1].startswith("ferox-disk")}


def do(cases, vm, *commands):
    for command in commands:
        status, said = cases.run(vm, command, 120)
        if status:
            raise OSError(f"{command} ended with {status}: {said}")


def answer(cases, vm, arguments="disks --json", sudo=True):
    status, said = cases.run(vm, f"{PLAN if sudo else PLAN.removeprefix('sudo -n ')} {arguments} >/tmp/answer.json")
    if status:
        raise OSError(f"ferox-plan {arguments} ended with {status}: {said}")
    # The serial console is too slow for the text itself.
    return json.loads(gzip.decompress(base64.b64decode(cases.ask(vm, "gzip -c /tmp/answer.json | base64"))))


def by_lsblk(cases, vm):
    """Every device with its size, and every edge, from lsblk. It has one row for each pair of a device and what is below, with the kernel's names."""
    numbers = dict(line.split() for line in cases.ask(vm, "lsblk --all --noheadings --raw --output KNAME,MAJ:MIN").splitlines())
    rows = [line.split(" ") for line in cases.ask(
        vm, "lsblk --all --bytes --noheadings --raw --output KNAME,PKNAME,SIZE,RO").splitlines()]
    return {"sizes": {numbers[name]: int(size) for name, _, size, _ in rows},
            "readOnly": sorted({numbers[name] for name, _, _, read_only in rows if read_only == "1"}),
            "edges": sorted({f"{numbers[name]} on {numbers[below]}" for name, below, _, _ in rows if below})}


def by_ferox(found):
    devices = found["devices"]
    return {"sizes": {device["number"]: device["capacity"]["value"]["bytes"] for device in devices},
            "readOnly": sorted(device["number"] for device in devices if device["readOnly"]["value"]),
            "edges": sorted(f"{device['number']} on {lower}" for device in devices for lower in device["restsOn"])}


def device(found, name):
    return next(device for device in found["devices"] if device["name"] == name)


def codes(found, name):
    return sorted({reason["code"] for reason in device(found, name)["reasons"]})


def inventory(cases):
    out = cases.args.out / "images"
    shutil.rmtree(out, ignore_errors=True)
    program = program_disk(out)
    images = {name: empty(out / f"{name}.img") for name in ("free", "large-blocks", "one", "swap", "two", "nested")}
    kinds = {"free": "virtio", "large-blocks": "nvme", "one": "sata", "two": "usb", "nested": "virtio", "swap": "sata"}
    disks = [Disk(program)] + [Disk(image, kinds[name], 4096 if name == "large-blocks" else 512) for name, image in images.items()]
    cases.disks = "disks " + ", ".join(f"{name} ({kind})" for name, kind in kinds.items())
    with cases.boot("inventory", disks=disks) as vm:
        prepare(cases, vm)
        found = names(cases, vm)
        disk = {name: found[number] for number, name in enumerate(images, 1)}
        nvme = disk["large-blocks"]
        do(cases, vm,
           f"printf 'label: gpt\\nsize=64MiB, name=\"first part\"\\nsize=32MiB\\n' | sudo -n sfdisk -q /dev/{nvme}",
           f"sudo -n mkfs.btrfs -q -L 'two disks' /dev/{disk['one']} /dev/{disk['two']}",
           f"printf 'label: gpt\\nsize=128MiB\\n' | sudo -n sfdisk -q /dev/{disk['nested']}",
           "sudo -n udevadm settle",
           f"echo 0 131072 linear /dev/{disk['nested']}1 0 | sudo -n dmsetup create lower",
           "echo 0 65536 linear /dev/mapper/lower 0 | sudo -n dmsetup create upper",
           f"sudo -n mkswap -q /dev/{disk['swap']} && sudo -n swapon /dev/{disk['swap']}",
           "sudo -n mkdir -p '/mnt/a b' /mnt/c && sudo -n udevadm settle",
           f"sudo -n mount /dev/{disk['one']} '/mnt/a b' && sudo -n mkdir '/mnt/a b/d' && sudo -n mount --bind '/mnt/a b/d' /mnt/c",
           "sudo -n udevadm settle")
        records = answer(cases, vm, "records")
        print("RECORDS " + json.dumps(records, separators=(",", ":")), flush=True)  # for a test without a guest
        print("LSBLK " + json.dumps(cases.ask(vm, "lsblk --all --bytes --output NAME,MAJ:MIN,TYPE,SIZE,RO,PKNAME,MOUNTPOINTS")),
              flush=True)
        plan = answer(cases, vm)
        print(cases.ask(vm, f"{PLAN} disks"), flush=True)
        cases.case("OSI-GRAPH/live-system", "Attach disks as virtio, NVMe, SATA and USB, with partitions, a Btrfs over two disks, two "
                   "mapped devices on each other, and swap. Ask ferox-plan and lsblk.",
                   expected="Both have the same devices, sizes, read-only flags and edges.",
                   require=by_lsblk(cases, vm), observed=by_ferox(plan), limits=(NOT_IN_IMAGE, MADE_UP))

        selectable = [device["name"] for device in plan["devices"] if device["number"] in plan["selectable"]]
        cases.case("OSI-GRAPH/reasons", "Look at the reasons for the same disks.",
                   expected="Only the empty disk and the one with an unused partition table can be selected. The others say why not.",
                   require={"selectable": sorted([disk["free"], nvme]), "held": [], "one": ["claimed", "mounted", "setMember"],
                            "two": ["claimed", "setMember"], "nested": ["claimed", "inUse"], "swap": ["claimed", "swap"],
                            "program": ["claimed", "mounted"]},
                   observed={"selectable": sorted(selectable), "held": plan["held"], "program": codes(plan, found[0]),
                             **{name: codes(plan, disk[name]) for name in ("one", "two", "nested", "swap")}},
                   limits=(NOT_IN_IMAGE, MADE_UP))

        targets = [[one["mount"]["target"], one["mount"]["root"], one["backing"].get("value")] for one in plan["mounts"]
                   if one["mount"]["target"].startswith("/mnt/")]
        member = device(plan, disk["one"])["number"]
        cases.case("OSI-GRAPH/mounts", "Mount that Btrfs at a place with a space in its name, and a directory of it at another.",
                   expected="Both mounts are on the device that was named, with their directories.",
                   require={"targets": [["/mnt/a b", "/", member], ["/mnt/c", "/d", member]],
                            "findmnt": "/mnt/a b /\n/mnt/c /d"},
                   observed={"targets": targets, "findmnt": cases.ask(
                       vm, "for m in '/mnt/a b' /mnt/c; do findmnt -no TARGET,FSROOT --raw \"$m\" | sed 's/\\\\x20/ /g'; done")},
                   limits=(NOT_IN_IMAGE, MADE_UP))

        tables(cases, vm, plan, nvme)
        ordinary = answer(cases, vm, sudo=False)
        cases.case("OSI-GRAPH/without-privilege", "Ask as the ordinary user, who may not read a disk.",
                   expected="The tables are unknown, the set of two disks is not taken for complete, and no disk for a free one.",
                   require={"selectable": [], "free": ["claimUnknown"], "table": "unknown",
                            "one": ["claimUnknown", "mounted", "setIncomplete"], "two": ["claimUnknown", "setIncomplete"]},
                   observed={"selectable": ordinary["selectable"], "free": codes(ordinary, disk["free"]),
                             "table": device(ordinary, nvme)["table"]["state"], "one": codes(ordinary, disk["one"]),
                             "two": codes(ordinary, disk["two"])}, limits=(NOT_IN_IMAGE, MADE_UP))
    cases.disks = ""


def tables(cases, vm, plan, name):
    """The GPT on a disk with blocks of 4096 bytes, before and after its backup is damaged."""
    by_sfdisk = json.loads(cases.ask(vm, f"sudo -n sfdisk --json /dev/{name}"))["partitiontable"]
    scheme = device(plan, name)["table"]["value"]
    cases.case("OSI-009/live-equal-copies", "Read the GPT of an NVMe disk with blocks of 4096 bytes, and ask sfdisk.",
               expected="Both copies agree, and they say what sfdisk says.",
               require={"state": "agreed", "partitions": [
                   [part["start"], part["start"] + part["size"] - 1, part["uuid"].lower(), part.get("name", "")]
                   for part in by_sfdisk["partitions"]]},
               observed={"state": scheme["state"], "partitions": [
                   [part["firstBlock"], part["lastBlock"], part["id"], part["name"]] for part in scheme["scheme"]["partitions"]]},
               limits=(NOT_IN_IMAGE, MADE_UP))
    last = 256 * MIB // 4096 - 1
    do(cases, vm, f"printf broken | sudo -n dd of=/dev/{name} bs=1 seek={last * 4096 + 40} conv=notrunc,fsync status=none",
       "sudo -n udevadm settle")
    before = cases.ask(vm, f"sudo -n sha256sum /dev/{name}")
    table = device(answer(cases, vm), name)["table"]["value"]
    cases.case("OSI-009/live-damaged-backup", "Overwrite six bytes in the header of the backup, and look again.",
               expected="Both observations are kept, and the disk has the same digest before and after the look.",
               require={"state": "conflict", "primary": "valid", "backup": "damaged", "unchanged": True},
               observed={"state": table["state"], **{copy: table["copies"][copy]["state"] for copy in ("primary", "backup")},
                         "reason": table["copies"]["backup"].get("reason"),
                         "unchanged": before == cases.ask(vm, f"sudo -n sha256sum /dev/{name}")}, limits=(NOT_IN_IMAGE, MADE_UP))


def member(path):
    """A disk that LVM would take for one of its own. The image has no LVM to make one."""
    body = struct.pack("<I", 32) + b"LVM2 001" + b"A" * 32 + struct.pack("<Q", 256 * MIB)
    body = body.ljust(492, b"\0")
    start = 0xf597a6cf  # where LVM starts its CRC-32, which it does not invert
    checksum = zlib.crc32(body, start ^ 0xffffffff) ^ 0xffffffff
    with empty(path).open("r+b") as image:
        image.seek(512)
        image.write(b"LABELONE" + struct.pack("<QI", 1, checksum) + body)
    return path


def in_use(cases):
    """Disks that are used in ways that no mount, swap or holder shows."""
    out = cases.args.out / "in-use-images"
    shutil.rmtree(out, ignore_errors=True)
    kinds = {"loop": "sata", "journal": "virtio", "data": "nvme", "elsewhere": "usb", "member": "virtio"}
    disks = [program_disk(out)] + [Disk((member if name == "member" else empty)(out / f"{name}.img"), kind)
                                   for name, kind in kinds.items()]
    cases.disks = "disks " + ", ".join(f"{name} ({kind})" for name, kind in kinds.items())
    with cases.boot("in-use", disks=disks) as vm:
        prepare(cases, vm)
        found = names(cases, vm)
        disk = {name: found[number] for number, name in enumerate(kinds, 1)}

        def look():
            plan = answer(cases, vm)
            free = [name for name in kinds if device(plan, disk[name])["number"] in plan["selectable"]]
            return {"held": plan["held"], "free": free, **{name: codes(plan, disk[name]) for name in kinds}}

        part = f"/dev/{disk['loop']}1"
        do(cases, vm,
           f"printf 'label: gpt\\nsize=128MiB\\n' | sudo -n sfdisk -q /dev/{disk['loop']}", "sudo -n udevadm settle",
           f"sudo -n mkfs.ext4 -q {part}", f"sudo -n mkfs.ext4 -q -F /dev/{disk['elsewhere']}",
           f"sudo -n mkfs.ext4 -q -F -b 4096 -O journal_dev /dev/{disk['journal']}",
           f"sudo -n mkfs.ext4 -q -F -b 4096 -J device=/dev/{disk['journal']} /dev/{disk['data']}",
           "sudo -n mkdir -p /mnt/loop /mnt/data /mnt/elsewhere", "sudo -n udevadm settle")
        unused = {"held": [], "free": ["loop", "data", "elsewhere"], "loop": [], "data": [], "elsewhere": [],
                  "journal": ["setIncomplete"], "member": ["setIncomplete"]}
        cases.case("OSI-GRAPH/not-in-use", "Make file systems on a partition and two disks, one of them with its journal on another disk. "
                   "A further disk has the label of LVM.", expected="Disks that nothing uses are free. The journal and the member of LVM "
                   "belong to something that is not known.", require=unused, observed=look(), limits=(NOT_IN_IMAGE, MADE_UP))

        loop = cases.ask(vm, f"sudo -n losetup --find --show {part}")
        do(cases, vm, f"sudo -n mount {loop} /mnt/loop", f"sudo -n mount /dev/{disk['data']} /mnt/data",
           "sudo -n systemd-run --quiet --unit=elsewhere --property=PrivateMounts=yes "
           f"sh -c 'mount /dev/{disk['elsewhere']} /mnt/elsewhere && exec sleep 3600'",
           "for i in $(seq 30); do sudo -n nsenter --mount --target \"$(systemctl show -P MainPID elsewhere)\" "
           "findmnt /mnt/elsewhere >/dev/null && break; sleep 1; done; [ \"$i\" -lt 30 ]", "sudo -n udevadm settle")
        name = loop.removeprefix("/dev/")
        cases.case("OSI-GRAPH/hidden-use", "Mount the partition through a loop device, the disk with the journal elsewhere, and the third "
                   "one for another program only. Ask ferox-plan, and the system for the holders and mounts.",
                   expected="None of the disks is free, though neither the holders nor the mounts name three of them.",
                   require={"held": [], "free": [], "loop": ["inUse"], "journal": ["claimed", "setIncomplete"],
                            "data": ["claimed", "mounted"], "elsewhere": ["claimed"], "member": ["setIncomplete"],
                            "holders": "", "mounted": f"/dev/{disk['data']}", "shows": part},
                   observed={**look(), "holders": cases.ask(vm, "cat " + " ".join(
                       f"/sys/class/block/{one}/holders/*/dev" for one in (part.removeprefix("/dev/"), disk["journal"], disk["elsewhere"]))
                       + " 2>/dev/null"),
                       "mounted": cases.ask(vm, "for one in " + " ".join(
                           [part, *(f"/dev/{disk[one]}" for one in ("journal", "data", "elsewhere"))])
                           + "; do findmnt -rno SOURCE --source \"$one\"; done"),
                       "shows": cases.ask(vm, f"cat /sys/block/{name}/loop/backing_file")},
                   limits=(NOT_IN_IMAGE, MADE_UP))

        do(cases, vm, "sudo -n umount /mnt/loop /mnt/data", f"sudo -n losetup --detach {loop}", "sudo -n systemctl stop elsewhere",
           "sudo -n udevadm settle")
        cases.case("OSI-GRAPH/use-ended", "Unmount all of them, and take the loop device away.",
                   expected="The same disks as before are free.", require=unused, observed=look(), limits=(NOT_IN_IMAGE, MADE_UP))
    cases.disks = ""


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [inventory, in_use]))
