#!/usr/bin/env python3
"""Prove that serial_vm.py cuts the power and breaks disks as it says, with a stand-in guest. Nothing here is Ferox.

    power_and_fault_test.py --iso SHELL.iso --accel kvm --out DIRECTORY [--runs 10]

SHELL.iso comes from make-fixture.sh. A file that the guest flushed has to survive a cut, and a write that reached the disk
without a flush has to be gone, in each of --runs cuts. Without a fault both survive. Then writes, reads and flushes fail at
a chosen place, once or always, and other places go on working. Needs qemu-img, mkfs.ext4 and debugfs, and no root.
Exit status: 0 when all was as expected, 1 when not, 2 when the machine cannot run it.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True

from serial_vm import ROOT_PROMPT, SerialVM, VMUnavailable

MIB = 1024 ** 2
FLUSHED, UNFLUSHED = 40, 41  # MiB of the second disk
PATTERN = b"written by the guest"


def make_disks(folder):
    files, raw = folder / "files.img", folder / "raw.img"
    for path in (files, raw):
        path.unlink(missing_ok=True)
        with path.open("wb") as image:
            image.truncate(64 * MIB)
    subprocess.run(["mkfs.ext4", "-q", files], check=True)
    return files, raw


def file_in(image, name):
    """A file of an ext4 image as the guest would see it after the next start, when the journal is replayed."""
    copy = image.with_suffix(".replayed")
    subprocess.run(["cp", "--sparse=always", image, copy], check=True)
    subprocess.run(["e2fsck", "-fy", copy], capture_output=True)
    text = subprocess.run(["debugfs", "-R", f"cat /{name}", copy], capture_output=True, text=True).stdout.strip()
    copy.unlink()
    return text


def raw_at(image, mib):
    with image.open("rb") as file:
        file.seek(mib * MIB)
        return file.read(len(PATTERN)) == PATTERN


def dd(mib, disk="vdb", more=""):
    return f"busybox dd if=/tmp/block of=/dev/{disk} bs=4096 count=1 seek={mib * 256} oflag=direct {more} 2>&1"


class Test:
    def __init__(self, args):
        self.args = args
        self.slow = 1 if args.accel == "kvm" else 8
        self.wrong = 0

    def boot(self, name, disks):
        return SerialVM(iso=self.args.iso, disks=disks, accel=self.args.accel, memory=512, out_dir=self.args.out / name,
                        lossy=True)

    def start(self, vm):
        vm.challenge(ROOT_PROMPT, 120 * self.slow)
        vm.run(f"busybox dmesg -n 1; busybox yes '{PATTERN.decode()}' | busybox head -c 4096 >/tmp/block", timeout=30 * self.slow)

    def check(self, name, wanted, seen):
        good = wanted == seen
        self.wrong += not good
        print(f"{'ok     ' if good else 'WRONG  '} {name}: {json.dumps(seen)}{'' if good else f', wanted {json.dumps(wanted)}'}", flush=True)

    def write_everything(self, vm):
        """A flushed and an unflushed file, and a flushed and an unflushed block. The line at the end is the moment."""
        self.start(vm)
        vm.run("busybox mkdir -p /mnt && busybox mount -t ext4 /dev/vda /mnt", timeout=30 * self.slow)
        vm.settle()
        vm.send(f"{dd(FLUSHED, more='conv=fsync')}; echo flushed | busybox dd of=/mnt/a conv=fsync 2>&1; {dd(UNFLUSHED)}; "
                "echo unflushed >/mnt/b; echo 'the mo''ment'\r")

    def observed(self, files, raw):
        return {"flushedFile": file_in(files, "a"), "unflushedFile": file_in(files, "b"),
                "flushedBlock": raw_at(raw, FLUSHED), "unflushedBlock": raw_at(raw, UNFLUSHED)}

    def cuts(self):
        results = []
        for number in range(self.args.runs):
            files, raw = make_disks(self.args.out)
            with self.boot("cut", (files, raw)) as vm:
                self.write_everything(vm)
                vm.cut_at("^the moment\n", 60 * self.slow)
            results.append(self.observed(files, raw))
            if not number:
                print("events:", "; ".join(vm.events))
        spread = [json.loads(text) for text in sorted({json.dumps(result) for result in results})]
        self.check(f"what {self.args.runs} cuts at the same line leave", [
            {"flushedFile": "flushed", "unflushedFile": "", "flushedBlock": True, "unflushedBlock": False}], spread)

    def no_fault(self):
        files, raw = make_disks(self.args.out)
        with self.boot("no-fault", (files, raw)) as vm:
            self.write_everything(vm)
            vm.expect("^the moment\n", 60 * self.slow)
            vm.expect(ROOT_PROMPT, 30 * self.slow)
            status, _ = vm.run("busybox umount /mnt && busybox sync", timeout=30 * self.slow)
            _, errors = vm.run("busybox dmesg | busybox grep -c 'I/O error'", timeout=30 * self.slow)
            vm.send("poweroff -f\r")
            vm.wait_exit(60 * self.slow)
        self.check("the same without a cut", {"flushedFile": "flushed", "unflushedFile": "unflushed", "flushedBlock": True,
                                              "unflushedBlock": True, "status": 0, "errors": "0"},
                   self.observed(files, raw) | {"status": status, "errors": errors})

    def faults(self):
        files, raw = make_disks(self.args.out)
        with self.boot("faults", (files, raw)) as vm:
            self.start(vm)

            def status(command):
                return vm.run(command, timeout=60 * self.slow)[0]

            def pair(command):
                return [status(command) != 0, status(command) != 0]

            sector = 10 * MIB // 512
            seen = {"before": status(dd(10))}
            vm.fail(1, "write", sector=sector, once=True)
            seen["writeOnce"] = pair(dd(10))
            vm.fail(1, "write", sector=sector)
            seen |= {"writeAlways": pair(dd(10)), "writeElsewhere": status(dd(11))}
            vm.fail(0, "read", sector=sector)
            seen |= {"readAlways": pair(f"busybox dd if=/dev/vda of=/dev/null bs=4096 count=1 skip={10 * 256} iflag=direct"),
                     "readElsewhere": status(f"busybox dd if=/dev/vda of=/dev/null bs=4096 count=1 skip={11 * 256} iflag=direct")}
            vm.fail(1, "flush")
            seen |= {"writeWithoutFlush": status(dd(12)), "flushAlways": pair(dd(12, more="conv=fsync"))}
            vm.cut_power()
        print("events:", "; ".join(vm.events))
        self.check("faults", {"before": 0, "writeOnce": [True, False], "writeAlways": [True, True], "writeElsewhere": 0,
                              "readAlways": [True, True], "readElsewhere": 0, "writeWithoutFlush": 0, "flushAlways": [True, True]}, seen)


    def losses(self):
        """QEMU killed from outside, and a console that is lost before the guest ends: both say nothing about the guest."""
        with self.boot("killed", ()) as vm:
            vm.expect(ROOT_PROMPT, 120 * self.slow)
            vm._process.kill()
            vm._process.wait()
        killed = vm.lost
        with self.boot("lost-then-ended", ()) as vm:
            vm.expect(ROOT_PROMPT, 120 * self.slow)
            vm.settle()
            vm.send("busybox sleep 5; poweroff -f\r")
            vm.settle(quiet=1)
            vm.lose_capture()
            vm.wait_exit(60 * self.slow)
        self.check("losses", {"killed": "machine lost: QEMU ended with status -9, and neither the guest nor the test had asked for it",
                              "lostThenEnded": "capture lost before the end of the guest: guest-shutdown"},
                   {"killed": killed, "lostThenEnded": vm.lost})


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--accel", choices=("tcg", "kvm"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=10)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    test = Test(args)
    try:
        for part in (test.cuts, test.no_fault, test.faults, test.losses):
            part()
    except VMUnavailable as error:
        print(f"Not run: {error}")
        return 2
    return 1 if test.wrong else 0


if __name__ == "__main__":
    sys.exit(main())
