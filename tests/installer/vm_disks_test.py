#!/usr/bin/env python3
"""Offer the installer every kind of disk that a virtual machine can have: unsafe, failing, vanishing, and connected in other ways.

    sudo python3 -B tests/installer/disk_contents.py CONTENTS    # prepares the disks that hold something, once
    python3 -B tests/installer/vm_disks_test.py --iso ISO --firmware bios --accel kvm --memory 3072 --out OUT --contents CONTENTS

Every disk is an image file of this test. A disk that has to stay as it is gets compared from outside, byte by byte.
"""
import argparse
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "tests/boot"), str(HERE), str(HERE.parents[1] / "image")]

import disk_contents  # noqa: E402
from disk_contents import DISKS, PASSPHRASE, fingerprint  # noqa: E402
from ferox_image import iso_layout  # noqa: E402
from guest_cases import main  # noqa: E402
from install_cases import (CHOICES, FINISHED, GIB, HEALTHY, PROCESS, UNFINISHED, Installer, blank, last_reason, log_in, slug,  # noqa: E402
                           start, stopped_at)
from serial_vm import ROOT_PROMPT, Disk  # noqa: E402

MINIMUM = 8 * GIB
PAYLOAD = "/ferox/x86_64/airootfs.sfs"


def prepared(cases, name):
    """A copy of a prepared disk, so that no test depends on another."""
    source = CONTENTS / f"{name}.img"
    if not source.exists():
        return None
    copy = cases.args.out / f"{name}.img"
    disk_contents.copy(source, copy)
    return copy


# --- Disks that must not be used, and disks whose content is shown -------------------------


def unsafe_disks(cases):
    """The live system comes from a USB drive here, which is itself one of the disks that must not be used."""
    out = cases.args.out
    members = [out / f"raid-{number}.img" for number in range(4)]
    for number, member in enumerate(members):
        disk_contents.raid_member(member, number % 2, b"inactive raid set"[:16] if number > 1 else b"active raid set.")
    images = {"active RAID 0": members[0], "active RAID 1": members[1], "inactive RAID 0": members[2], "inactive RAID 1": members[3],
              "unlocked": prepared(cases, "encrypted"), "mounted": prepared(cases, "linux-cut-off"),
              "unreadable": blank(out / "unreadable.img"), "small": blank(out / "small.img", MINIMUM - 512),
              "vanishing": blank(out / "vanishing.img")}
    before = {name: fingerprint(image) for name, image in images.items()}
    names = list(images)
    cases.route, cases.disks = "usb", "disks " + ", ".join(names)
    with cases.boot("unsafe", usb=True, disks=[Disk(image, "usb" if name == "vanishing" else "virtio")
                                               for name, image in images.items()]) as vm:
        here = Installer(cases, vm)
        disks = {names[number]: disk for number, disk in here.disks().items()}
        own = here.ask("lsblk -nrspo NAME,TYPE $(blkid -U $(tr ' ' '\\n' </proc/cmdline | sed -n 's/^archisosearchuuid=//p')) "
                       "| awk '$2 == \"disk\" { print $1 }'")
        # The kernel assembles the set without mdadm. Read-only, so that it does not write to its members either.
        numbers = " ".join(f"$(cat /sys/class/block/{disks[name][5:]}/dev)" for name in ("active RAID 0", "active RAID 1"))
        raid = here.ask("modprobe raid1; echo md9 >/sys/module/md_mod/parameters/new_array; cd /sys/block/md9/md && echo 1.2 >metadata_version "
                        f"&& for n in {numbers}; do echo $n >new_dev; done; echo readonly >array_state; cat array_state; cd")
        here.ask(f"printf %s '{PASSPHRASE.decode()}' | cryptsetup open --readonly --key-file - {disks['unlocked']} secret")
        here.ask(f"mount -o ro,noload {disks['mounted']}1 /mnt")
        vm.fail(names.index("unreadable"), "read")
        reasons = {"active RAID 0": "in use by md9", "active RAID 1": "in use by md9",
                   "inactive RAID 0": "belongs to a storage set (linux_raid_member)",
                   "inactive RAID 1": "belongs to a storage set (linux_raid_member)", "unlocked": "in use by dm-0",
                   "mounted": "is in use (mounted or swap): /mnt", "unreadable": "cannot be read", "small": "it is too small",
                   "the live USB drive": "the medium this live system was started from"}
        listing = here.ask("ferox-install", 180)
        seen, said = {}, {}
        for name, reason in reasons.items():
            disk = own if name == "the live USB drive" else disks[name]
            looked, output = here.run(f"ferox-install --disk {disk}", 120)
            tried = here.install(disk, timeout=120)
            listed = listing.partition(f"{disk} ")[2].split("\n  /dev/")[0]
            seen[name] = {"preview": looked, "install": tried["status"], "left": tried["left"],
                          "reason": all(reason in text for text in (output, tried["output"], listed)),
                          "saysNothingWasWritten": f"Nothing was written to {disk}." in tried["output"]}
            said[name] = [line for line in output.splitlines() if disk in line or "it " in line][:4]
        free = disks["vanishing"]
        usable = free in listing and "cannot be used" not in listing.partition(f"{free} ")[2].split("\n  /dev/")[0]
        cases.case("INS-009/unsafe-disks", "Attach RAID members, an unlocked encrypted disk, a mounted one, one that returns errors, one that "
                   "is a sector too small, and one that is free. List them, preview each, and try to install.",
                   expected="Each unsafe disk is refused with its reason, and only the free one can be used.",
                   require={"seen": {name: {"preview": 1, "install": 1, "left": [], "reason": True, "saysNothingWasWritten": True}
                                     for name in reasons}, "freeDiskIsUsable": True, "raid": "readonly"},
                   observed={"seen": seen, "said": said, "freeDiskIsUsable": usable, "raid": raid.splitlines()[-1:][0] if raid else ""})

        vm.settle()
        vm.send(f"ferox-install --disk {free} --install --user tester {CHOICES}\r")
        for _ in range(2):
            vm.expect(r"(Password for tester|The same password again): ", 120 * cases.slow)
            vm.settle()
            vm.send(here.password + "\r", secret=True)
        vm.expect("Anything else cancels: ", 60 * cases.slow)
        vm.unplug_disk(names.index("vanishing"))
        vm.settle(quiet=3, limit=15)
        vm.send(f"{free}\r")
        end = vm.expect(rf"([\s\S]*)Nothing was written to {free}\.\n", 60 * cases.slow)[1]
        vm.expect(ROOT_PROMPT, 60)
        cases.case("INS-009/disk-taken-away", "Take the free disk away while its preview is on the screen, and then confirm.",
                   expected="It stops before the first write.",
                   require={"started": False, "reason": True, "left": "0"},
                   observed={"started": "==> " in end, "reason": "is not the disk that was shown any more" in end,
                             "said": end.strip().splitlines()[-3:], "left": here.ask("grep -c /run/ferox-install /proc/mounts")})
        here.ask("umount /mnt; cryptsetup close secret")
        here.power_off()
    changed = [name for name, image in images.items() if fingerprint(image) != before[name]]
    cases.case("INS-009/untouched", "Compare all of these disks with what they held before.",
               expected="None has a written block or a changed digest.", require={"changed": [], "disks": len(images)},
               observed={"changed": changed, "disks": len(images)})
    for image in images.values():
        image.unlink()
    cases.route, cases.disks = "optical", ""


def contents(cases):
    """The preview on disks with something on them, read with the drivers of Ferox itself."""
    images = {name: prepared(cases, name) for name in DISKS}
    absent = [name for name, image in images.items() if not image]
    images = {name: image for name, image in images.items() if image}
    before = {name: fingerprint(image) for name, image in images.items()}
    cases.disks = f"disks {', '.join(images)}"
    seen, said, inside = {}, {}, {}
    with cases.boot("contents", disks=tuple(images.values())) as vm:
        here = Installer(cases, vm)
        disks = here.disks()
        for number, name in enumerate(images):
            digest = f"sha256sum <{disks[number]}"
            first = here.ask(digest, 300) if name == "damaged-table" else ""
            status, output = here.run(f"ferox-install --disk {disks[number]}", 180)
            if first:
                inside = {"damagedTableSameInside": here.ask(f"blockdev --flushbufs {disks[number]}; {digest}", 300) == first}
            wanted = [*DISKS[name][1], *(["holds Windows"] if name == "windows" else [])]
            if name == "damaged-table":
                # UEFI has repaired the first copy before Linux started; a BIOS does not look at it.
                wanted = (['"only-in-the-copy"', 'ext4 "still-there"', "files, but no system"] if cases.args.firmware == "uefi"
                          else ["a partition table that the kernel does not follow. Partitions in the table: 1"])
            seen[name] = {"status": status, "missing": [text for text in wanted if text not in output]}
            said[name] = [line.strip() for line in output.splitlines() if line.startswith("      ")][:4]
        here.power_off()
    changed = [name for name, image in images.items() if fingerprint(image) != before[name]]
    repaired = [name for name in changed if name == "damaged-table" and cases.args.firmware == "uefi"]
    cases.case("INS-010/contents", "Preview prepared disks with Windows, two Linux systems, Ferox in four states, an encrypted disk, "
               "unknown data and nothing.",
               expected="The text names what was prepared, and calls encrypted and unknown content neither empty nor blank.",
               require={"seen": {name: {"status": 0, "missing": []} for name in images}}, observed={"seen": seen, "said": said},
               limits=[f"Not run, because it could not be prepared: {', '.join(absent)}"] if absent else ())
    cases.case("INS-007/contents", "Compare these disks with what they held before, two of them with a journal that waits to be replayed "
               "and one with a damaged partition table.",
               expected="The digests agree.", require={"changed": [], "damagedTableSameInside": True},
               observed={"changed": [name for name in changed if name not in repaired], "repairedByTheFirmware": repaired, **inside,
                         "disks": sorted(images)},
               limits=("UEFI (OVMF) writes the first copy of a damaged partition table again before anything of Ferox runs. That disk is "
                       "compared inside the guest, before and after the preview.",) if repaired else ())
    for image in images.values():
        image.unlink()
    cases.disks = ""


def lost_line(cases):
    """The serial line hangs up while the installer waits for the last answer."""
    target = blank(cases.args.out / "target.img")
    with cases.boot("lost-line", disks=(target,)) as vm:
        here = Installer(cases, vm)
        # systemd ends the session on the line and hangs it up, as a modem or a USB adapter does when it is pulled out.
        here.ask("systemd-run --quiet --on-active=25 systemctl restart serial-getty@ttyS0.service")
        vm.settle()
        vm.send(f"ferox-install --disk /dev/vda --install --user tester {CHOICES}\r")
        for _ in range(2):
            vm.expect(r"(Password for tester|The same password again): ", 60 * cases.slow)
            vm.settle()
            vm.send(here.password + "\r", secret=True)
        vm.expect("Anything else cancels: ", 20 * cases.slow)
        again = Installer(cases, vm)
        again.ask("sleep 3; sync")
        observed = {"running": again.ask(f"pgrep --count --full {PROCESS}"), "left": again.ask("grep -c /run/ferox-install /proc/mounts"),
                    "directories": again.ask("ls -d /run/ferox-install.* 2>/dev/null"), "blocks": target.stat().st_blocks,
                    "passwordInFiles": again.ask(f"grep -rlF -- {here.password[:8]}'{here.password[8:]}' /root /home /run /tmp /var/tmp "
                                                 "/var/log 2>/dev/null; journalctl -q --no-pager | grep -cF -- "
                                                 f"{here.password[:8]}'{here.password[8:]}'").splitlines()}
        again.power_off()
    cases.case("INS-008/lost-serial-line", "Hang up the serial line while the installer waits for the disk's path, and log in again.",
               expected="The installer has ended, nothing is mounted, no block is written, and the password is in no file and not in the log.",
               require={"running": "0", "left": "0", "directories": "", "blocks": 0, "passwordInFiles": ["0"]}, observed=observed)
    target.unlink()


# --- Other connections, sectors and sizes ---------------------------------------------------


def connections(cases):
    out = cases.args.out
    kinds = {"nvme": Disk(blank(out / "nvme.img"), "nvme"), "sata": Disk(blank(out / "sata.img"), "sata"),
             "usb": Disk(blank(out / "usb.img"), "usb"), "sectors of 4096": Disk(blank(out / "sectors.img"), "virtio", 4096),
             "smallest": Disk(blank(out / "smallest.img", MINIMUM)), "too small": Disk(blank(out / "small.img", MINIMUM - 512))}
    names, results = list(kinds), {}
    cases.disks = "disks " + ", ".join(f"{name}: {disk.connection}, {disk.path.stat().st_size} bytes, sectors of {disk.sector}"
                                       for name, disk in kinds.items())
    with cases.boot("connections", disks=tuple(kinds.values())) as vm:
        here = Installer(cases, vm)
        disks = here.disks()
        for number, name in enumerate(names):
            result = here.install(disks[number])
            results[name] = {"status": result["status"], "left": result["left"], "finished": bool(re.search(FINISHED, result["output"])),
                             "said": result["output"].splitlines()[-3:] if result["status"] == 0 else last_reason(result["output"])[-12:]
                             or result["output"].splitlines()[-3:]}
        here.power_off()

    bios = cases.args.firmware == "bios"
    for name, disk in kinds.items():
        result = results[name]
        if name == "too small" or (bios and disk.sector != 512):
            reason = "too small" if name == "too small" else "A computer that starts with BIOS"
            cases.case(f"INS-018/{slug(name)}", f"Install onto a disk that is refused on purpose: {name}.", expected="It is refused, with no write.",
                       require={"status": 1, "blocks": 0, "reason": True, "left": []},
                       observed={**result, "blocks": disk.path.stat().st_blocks, "reason": reason in " ".join(result["said"])})
            continue
        # The same way first. Then the disk moves to another connection, in a machine that has only that.
        moves = {"nvme": ["nvme", "sata"], "sata": ["sata", "nvme"], "usb": ["usb", "virtio"]}.get(disk.connection, ["virtio", "usb"])
        if disk.sector != 512:
            moves = ["virtio", "nvme"]
        starts = {}
        for connection in moves if result["finished"] else ():
            with start(cases, Disk(disk.path, connection, disk.sector), f"start-{slug(name)}-{connection}", snapshot=False) as vm:
                starts[connection] = log_in(cases, vm, here.password)
                if name == "smallest" and connection == "virtio":
                    result["secondSnapshot"], _ = vm.run("btrfs --quiet subvolume snapshot -r / /.snapshots/second && sync -f /", ROOT_PROMPT, 120 * cases.slow)
                    result["free"] = vm.run("df -h --output=size,used,avail / | tail -n1", ROOT_PROMPT, 60 * cases.slow)[1].split()
                vm.settle()
                vm.send("poweroff\r")
                vm.wait_exit(120 * cases.slow)
        cases.case(f"INS-018/{slug(name)}", f"Install onto a disk of this kind: {name}. Start it alone, and once more behind another connection.",
                   expected="Each start ends at a login of the installed system.",
                   require={"status": 0, "finished": True, "left": [], "starts": {connection: HEALTHY for connection in moves},
                            **({"secondSnapshot": 0} if name == "smallest" else {})},
                   observed={**result, "starts": starts})
    for disk in kinds.values():
        disk.path.unlink()
    cases.disks = ""


# --- Disks and media that fail ---------------------------------------------------------------


def faults(cases):
    """Each fault, one after the other on the same disk, and at last an installation without one."""
    target, sentinel = blank(cases.args.out / "target.img"), cases.args.out / "sentinel.img"
    sentinel.write_bytes(bytes(range(256)) * 65536)
    before = fingerprint(sentinel)
    place = iso_layout.files(cases.args.iso)[0][PAYLOAD]
    middle = (place["start"] + place["bytes"] * 6 // 10) // 512
    with cases.boot("faults", disks=(target, sentinel)) as vm:
        here = Installer(cases, vm)
        # Stand-ins in front of the real commands: one fills the disk, one damages the copy behind the installer's back.
        here.ask(r"""mkdir -p /run/full /run/damage
printf '%s\n' '#!/bin/sh' 'case "$*" in *--no-target-directory*) for last; do :; done; fallocate -l 11200M "$last/filler";; esac' 'exec /usr/bin/cp "$@"' >/run/full/cp
printf '%s\n' '#!/bin/sh' 'cd /run/ferox-install.*/target || exit 1' 'printf x | dd of=usr/bin/less bs=1 seek=99 conv=notrunc status=none' 'rm usr/bin/nano' 'chown 5 usr/bin/man' 'exec /usr/bin/systemd-id128 "$@"' >/run/damage/systemd-id128
chmod +x /run/full/cp /run/damage/systemd-id128""")

        def judge(name, situation, expected, result, stages, wanted):
            output = result["output"]
            cases.case(f"{name}", situation, expected=expected,
                       require={"failed": True, "saysUnfinished": True, "saysInstalled": False, "stage": True, "reason": True, "left": []},
                       observed={"failed": result["status"] not in (0, None), "saysUnfinished": UNFINISHED in output,
                                 "saysInstalled": "Ferox is installed" in output, "stage": any(stage in (stopped_at(output) or "") for stage in stages),
                                 "stoppedAt": stopped_at(output), "reason": all(re.search(text, output) for text in wanted), "left": result["left"],
                                 "said": last_reason(output), "events": vm.events[-2:]},
                       limits=("Fault made by QEMU between the guest and the image file; not a broken physical disk.",))

        def during(pattern, fault, disk=0):
            """Install, and let something fail as soon as the installer prints a line."""
            vm.settle()
            vm.send(f"{here.command('/dev/vda')}; echo \"ended with $?.\"\r")
            vm.expect(pattern, 120 * cases.slow)
            fault()
            end = vm.expect(r"([\s\S]*)^ended with (\d+)\.\n", 900 * cases.slow)
            vm.expect(ROOT_PROMPT, 60)
            vm.heal(disk)
            left = here.ask("grep -c /run/ferox-install /proc/mounts")
            # The lines before the pattern were consumed. The stage is in what follows.
            return {"status": int(end[2]), "output": "==> " + end[1], "left": [] if left == "0" else left}

        # The program that writes next meets the error itself, or finds that Btrfs has stopped taking writes because of it.
        failing = "Input/output error|Read-only file system"
        vm.fail(0, "write", sector=0)
        result = here.install("/dev/vda")
        vm.heal(0)
        judge("INS-014/first-write", "Let the first sector refuse to be written.", "It stops at the first step.", result, ["Partitioning"],
              ["Input/output error"])
        result = during("==> Copying the system", lambda: vm.fail(0, "write"))
        judge("INS-014/writes-in-the-middle", "Let every write fail from the start of the copy on.", "It stops, with the reason.", result,
              ["Copying", "Configuring", "Making", "Comparing"], [failing])
        result = during("==> Copying the system", lambda: vm.fail(0, "flush"))
        judge("INS-014/flush", "Let the disk take every write, but fail each flush.", "It stops, with the reason.", result,
              ["Copying", "Configuring", "Making", "Comparing"], [failing])
        result = during("==> Configuring", lambda: vm.fail(0, "write", once=True))
        judge("INS-014/one-write-back", "Let a single write fail, when the copied data is written back later.",
              "It stops, with the reason.", result, ["Configuring", "Making", "Comparing"], [failing])
        # No other program meets this one. The installer's own last check has to.
        result = during("==> Comparing the copy", lambda: vm.fail(0, "flush"))
        judge("INS-014/last-flush", "Let each flush fail when everything has been copied and configured.",
              "The installer itself refuses to call that finished.", result, ["Comparing"], ["/dev/vda did not take all data"])
        here.ask("echo 3 >/proc/sys/vm/drop_caches")
        vm.fail("medium", "read", sector=middle)
        result = here.install("/dev/vda")
        vm.heal("medium")
        judge("INS-014/unreadable-medium", "Let one place in the middle of the live medium's root be unreadable.", "The copy stops and says so.",
              result, ["Copying"], ["Input/output error"])
        here.ask("echo 3 >/proc/sys/vm/drop_caches")
        result = here.install("/dev/vda", before="PATH=/run/full:$PATH")
        judge("INS-014/full-target", "Fill the target while it is written.", "It stops and says that there is no space.", result, ["Copying"],
              ["No space left on device"])
        result = here.install("/dev/vda", before="PATH=/run/damage:$PATH")
        judge("INS-015/damaged-copy", "Change one byte, remove one file and give one to another owner between the copy and the comparison.",
              "The installation stops and names the three files.", result, ["Comparing"],
              ["changed /usr/bin/less", "missing /usr/bin/nano", "changed /usr/bin/man"])
        result = here.install("/dev/vda")
        cases.case("INS-014/no-fault", "Install onto the same disk without a fault.", expected="It succeeds.",
                   require={"status": 0, "finished": True, "left": []},
                   observed={"status": result["status"], "finished": bool(re.search(FINISHED, result["output"])), "left": result["left"],
                             "said": result["output"].splitlines()[-4:]})
        here.power_off()
    cases.case("INS-014/other-disk", "Compare the second disk of this machine with what it held before.", expected="It is the same.",
               require={"unchanged": True}, observed={"unchanged": fingerprint(sentinel) == before})
    target.unlink()
    sentinel.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--contents", type=Path, required=True)
    own, rest = parser.parse_known_args()
    CONTENTS = own.contents
    sys.exit(main(__doc__, __file__, [unsafe_disks, contents, lost_line, connections, faults], rest))
