#!/usr/bin/env python3
"""Give the initramfs of an ISO a medium with one fault each, and see where it stops.

QEMU loads the kernel and the initramfs of the ISO itself, with the command line of its boot entry. So the boot loader is
no part of this, and a copy with a fault starts like the original. One intact start is the control. A disk with a look-alike
root is attached every time. It must stay unused and byte-identical, and so must the drive with the ISO in the intact start.
"""

from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile

from guest_cases import main
from serial_vm import LIVE_PROMPT, SerialVM, sha256

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import iso_layout  # noqa: E402

EARLY_PROMPT = r"\[rootfs [^\]]*\]# "
RECORD = "/run/initramfs/live-root"
PAYLOAD, DIGEST = "/ferox/x86_64/airootfs.sfs", "/ferox/x86_64/airootfs.sha512"
UPPER, LOWER = "/run/archiso/cowspace/upperdir", "/run/archiso/airootfs"
DIRECT = ("QEMU loaded the kernel and the initramfs itself. No firmware, boot loader or boot entry of the ISO was used.",)
COPY = (*DIRECT, "The medium was a disposable copy of the ISO with the described change.")


class Lab:
    """The parts of the ISO that the starts need, and the disk that nothing may touch."""

    def __init__(self, cases):
        self.cases, self.iso = cases, cases.args.iso.resolve()
        cases.route = "direct"
        self.files = iso_layout.files(self.iso)[0]
        # Parts of the ISO, so nothing of it stays among the results.
        self.directory = tempfile.TemporaryDirectory(dir=cases.args.out)
        self.work = Path(self.directory.name).resolve()
        for name in ("vmlinuz-linux", "initramfs-linux.img"):
            (self.work / name).write_bytes(self.read(f"/ferox/boot/x86_64/{name}"))
        options = re.search(r"^options\s+(.+)$", self.read("/loader/entries/01-ferox.conf").decode(), re.MULTILINE)[1]
        self.uuid = re.search(r"archisosearchuuid=(\S+)", options)[1]
        self.command = f"{options} loglevel=3 rootdelay=5"  # shorter than the usual 30 seconds
        tree = self.work / "tree/ferox/x86_64"
        tree.mkdir(parents=True)
        (tree / "airootfs.sfs").write_text("a look-alike root\n")
        self.witness = self.work / "witness.img"
        subprocess.run(["mkfs.ext4", "-q", "-L", "FEROX_010A1", "-d", self.work / "tree", self.witness, "64M"], check=True)
        self.witness_digest = sha256(self.witness)

    def __enter__(self):
        return self

    def __exit__(self, *_exception):
        self.directory.cleanup()

    def read(self, name: str) -> bytes:
        place = self.files[name]
        with self.iso.open("rb") as stream:
            stream.seek(place["start"])
            return stream.read(place["bytes"])

    @contextmanager
    def copy(self, change):
        """A copy of the ISO. `change` gets the open file and edits it in place."""
        path = self.work / "copy.iso"
        shutil.copyfile(self.iso, path)
        try:
            with path.open("r+b") as stream:
                change(stream)
            yield path
        finally:
            path.unlink()

    @contextmanager
    def start(self, name: str, append: str = "", **options):
        print(f"--- start {name}", flush=True)
        args = self.cases.args
        vm = SerialVM(firmware=args.firmware, accel=args.accel, memory=args.memory, out_dir=args.out / name,
                      kernel=self.work / "vmlinuz-linux", initramfs=self.work / "initramfs-linux.img",
                      append=f"{self.command} {append}", disks=(self.witness,), **options)
        self.cases.identity = vm.identity
        with vm:
            yield vm

    def early(self, vm, command: str) -> str:
        return vm.run(command, EARLY_PROMPT, 60 * self.cases.slow)[1]

    def shell(self, vm) -> list[str]:
        """Wait for the early shell, and read what the hook has recorded so far."""
        vm.challenge(EARLY_PROMPT, 300 * self.cases.slow)
        return record(self.early(vm, f"cat {RECORD}"))

    def stopped(self, vm) -> dict:
        """What there is to see after a stop."""
        lines = self.shell(vm)
        mounts = [line.split()[1] for line in self.early(vm, "cat /proc/mounts").splitlines()]
        return {"stop": next((line.split(": ")[0].removeprefix("STOP at ") + ": " + line.split(": ")[1]
                              for line in reversed(lines) if line.startswith("STOP")), None),
                "handovers": count(lines, "handover"),
                "mounted": [place for place in mounts if place.startswith(("/run/archiso", "/sysroot"))], "record": lines}

    def unchanged(self) -> dict:
        return {"witnessUnchanged": sha256(self.witness) == self.witness_digest}


NOTHING = {"handovers": 0, "mounted": [], "witnessUnchanged": True}


def record(text: str) -> list[str]:
    return [line.removeprefix("live-root: ") for line in text.splitlines() if line.startswith("live-root: ")]


def count(lines: list[str], start: str) -> int:
    return sum(line.startswith(start) for line in lines)


def having(lines: list[str], start: str) -> str | None:
    return next((line for line in lines if line.startswith(start)), None)


def intact_medium(cases):
    with Lab(cases) as lab:
        size, digest = lab.files[PAYLOAD]["bytes"], hashlib.sha512(lab.read(PAYLOAD)).hexdigest()
        # A copy that the guest could write to.
        with lab.copy(lambda _stream: None) as stick, lab.start("intact", "break=medium", iso=stick, usb=True, usb_writes=True) as vm:
            first = lab.shell(vm)
            before = lab.early(vm, "cat /run/initramfs/live-devices").splitlines()
            used = lab.early(vm, "cat /proc/mounts").count("/run/archiso")
            vm.send("exit\r")
            cases.log_in(vm)
            lines = record(cases.ask(vm, f"cat {RECORD}"))
            mounts = {row.split()[1]: row.split() for row in cases.ask(vm, "cat /proc/mounts").splitlines()}
            running = cases.ask(vm, "cat /proc/sys/kernel/random/boot_id")
            program = cases.ask(vm, "cat /proc/1/comm")
            volatile(cases, vm)
            vm.cut_power()
            unwritten = sha256(stick) == cases.iso_sha256
        lab.identity_line = having(lines, "medium: opened")
        rows = [row.split() for row in before]
        media = [row for row in rows if row[5] == lab.uuid]
        selected = having(first, "medium: ")
        cases.case("OSB-143/one-medium", "Attach the ISO as a USB drive beside an unrelated disk.",
                   expected="Inventory records one eligible medium.",
                   require={"eligible": ["sda"], "unrelated": ["vda"]},
                   observed={"eligible": sorted({row[0] for row in media}),
                             "unrelated": sorted({row[0] for row in rows} - {row[0] for row in media}), "devices": before},
                   limits=DIRECT)
        cases.case("OSB-144/two-names", "Look at a USB drive that shows the same file system as a disk and as its first partition.",
                   expected="Only one underlying object is selected.",
                   require={"names": ["sda", "sda1"], "selected": "medium: sda is the only candidate, with the names sda sda1. "
                                                                  "Using /dev/sda1", "mountedBefore": 0},
                   observed={"names": [row[1] for row in media], "selected": selected, "mountedBefore": used}, limits=DIRECT)
        cases.case("OSB-145/held-identity", "Leave the selected medium in place until it is opened.",
                   expected="Open succeeds against the same recorded device.",
                   require={"opened": "medium: opened /dev/sda1, the same as selected", "source": "/dev/sda1"},
                   observed={"selected": selected, "opened": lab.identity_line, "source": mounts["/run/archiso/bootmnt"][0]},
                   limits=DIRECT)
        cases.case("OSB-146/stable-medium", "Look at all devices again before the payload is opened.",
                   expected="The identity remains equal to the captured selection.",
                   require={"opened": "medium: opened /dev/sda1, the same as selected", "attempts": 1, "stops": 0},
                   observed={"opened": lab.identity_line, "captured": [row for row in before if row.split()[0] == "sda"],
                             "attempts": count(lines, "attempt"),
                             "stops": count(lines, "STOP")}, limits=DIRECT)
        cases.case("OSB-147/named-payload", "Look for the packed root on the selected medium.",
                   expected="The expected payload is located.",
                   require={"payload": f"payload: {PAYLOAD} on /dev/sda1, {size} bytes"},
                   observed={"payload": having(lines, "payload")}, limits=DIRECT)
        cases.case("OSB-148/complete-read", "Read the packed root to its end in the guest.",
                   expected="Confirm the observed size and digest.",
                   require={"contents": f"contents: {size} bytes with the recorded digest sha512:{digest}"},
                   observed={"contents": having(lines, "contents")},
                   limits=(*DIRECT, "The digest it is compared with lies on the same medium, so it shows damage only."))
        base = mounts[LOWER]
        cases.case("OSB-149/approved-format", "Mount the packed root with the kernel's SquashFS reader.",
                   expected="The read-only mount checkpoint is reached.",
                   require={"format": "format: SquashFS", "mounted": "squashfs", "readOnly": True},
                   observed={"format": having(lines, "format"), "mounted": base[2], "readOnly": "ro" in base[3].split(","),
                             "checkpoint": having(lines, "root")}, limits=DIRECT)
        cases.case("OSB-151/one-handover", "Start the intact ISO to a login.",
                   expected="Capture a single accepted handoff.",
                   require={"handovers": 1, "sameStart": True, "firstProgram": "systemd"},
                   observed={"handovers": count(lines, "handover"), "handover": having(lines, "handover"),
                             "sameStart": f"attempt 1 of the start {running}," in (having(lines, "handover") or ""),
                             "firstProgram": program}, limits=DIRECT)
        intact = {**lab.unchanged(), "mediumUnchanged": unwritten}
        for criterion, situation, expected, require, observed in cases.volatile:
            cases.case(criterion, situation, expected=expected, require={**require, "witnessUnchanged": True, "mediumUnchanged": True},
                       observed={**observed, **intact}, limits=DIRECT)


def volatile(cases, vm):
    """Write into the running system, first a little and then more than it has room for."""
    layer = f"sudo find {UPPER} -type f -printf '/%P\\n' | sort"
    base = f"sudo find {LOWER} -xdev -printf '%P %s %T@\\n' | sha256sum | cut -d' ' -f1"
    name = f"/srv/ferox-{secrets.token_hex(4)}"
    files, lower = set(cases.ask(vm, layer).splitlines()), cases.ask(vm, base, 120)
    cases.ask(vm, f"echo small | sudo tee {name} >/dev/null")
    new = sorted(line for line in set(cases.ask(vm, layer).splitlines()) - files if line.startswith("/srv"))
    small = {"newInLayer": new, "inBase": cases.ask(vm, f"test -e {LOWER}{name} && echo yes || echo no"),
             "baseUnchanged": cases.ask(vm, base, 120) == lower}
    status, output = cases.run(vm, f"sudo dd if=/dev/zero of={name}.full bs=1M", 300)
    room = cases.ask(vm, "df --output=avail,size,fstype -B1 /run/archiso/cowspace | tail -n 1").split()
    full = {"refused": status != 0, "message": output.splitlines()[0] if output else "", "left": int(room[0]),
            "fileSystem": room[2], "baseUnchanged": cases.ask(vm, base, 120) == lower,
            "witnessMounted": cases.ask(vm, "lsblk -no MOUNTPOINTS /dev/vda"), "size": int(room[1])}
    cases.ask(vm, f"sudo rm {name} {name}.full")
    cases.volatile = [
        ("OSB-150/small-file", "Create a small file in the running live system.", "Only the designated temporary layer changes.",
         {"newInLayer": [name], "inBase": "no", "baseUnchanged": True}, small),
        ("OSB-150/full-layer", "Write until the memory layer, 256 MiB, has no room.",
         "Record capacity failure and show no writes to adjacent storage.",
         {"refused": True, "message": f"dd: error writing '{name}.full': No space left on device", "left": 0, "fileSystem": "tmpfs",
          "baseUnchanged": True, "witnessMounted": ""}, full)]


def stop(cases, lab, name, criteria, situation, expected, stage, says, *, limits=DIRECT, append="", act=None, **options):
    """One start that has to stop at `stage`, with a sentence that matches `says`."""
    with lab.start(name, append, **options) as vm:
        if act:
            lab.shell(vm)
            act(vm)
            vm.send("exit\r")
        seen = lab.stopped(vm)
    seen |= lab.unchanged() | {"reason": bool(re.search(says, having(seen["record"], "STOP") or ""))}
    for criterion in criteria:
        cases.case(criterion, situation, expected=expected, require={"stop": stage, "reason": True, **NOTHING}, observed=seen,
                   limits=limits)
    return seen


def media_faults(cases):
    with Lab(cases) as lab:
        stop(cases, lab, "no-medium", ("OSB-143/no-medium", "SYS-005/missing-medium"), "Attach only the unrelated disk.",
             "Report no candidates rather than an unsupported file system, and name the stage.", "medium: no-medium",
             "no candidate: none of 1 devices has this identity")
        stop(cases, lab, "two-media", ("OSB-144/two-media", "SYS-005/two-media"),
             "Attach the ISO as a disc and a clone of it as a USB drive.",
             "Require disambiguation without mounting either as the live root, and name the stage.", "medium: ambiguous-medium",
             "sda sr0 have the same identity. None is used", iso=lab.iso, usb_drive=lab.iso)
        stop(cases, lab, "unplugged", ("OSB-145/unplugged",), "Unplug the USB drive after it was selected and before it is opened.",
             "Report loss of the selected source rather than trying its neighbor.", "medium: medium-lost",
             "sda with the selected medium is gone. No other device is used", append="break=medium", iso=lab.iso, usb=True,
             act=lambda vm: vm.unplug_medium())

        other = lab.work / "other.iso"
        with lab.iso.open("rb") as stream:
            data = bytearray(stream.read(1 << 20))
        volume = 16 * iso_layout.SECTOR
        data[volume + 830:volume + 846] = b"2001010100000000"  # when it was modified, which is the identity
        with other.open("wb") as stream:
            stream.write(data)
            stream.truncate(lab.iso.stat().st_size)  # only the start of it is ever read
        with lab.start("replaced", "break=medium", iso=lab.iso) as vm:
            first = lab.shell(vm)
            vm.change_disc(other)
            vm.send("exit\r")
            seen = lab.stopped(vm)
            vm.change_disc(lab.iso)
            vm.send("exit\r")
            again = lab.shell(vm)
        seen |= lab.unchanged()
        cases.case("OSB-146/replaced-disc", "Change the disc in the drive after the selection. Then put the "
                   "first one back and leave the shell.",
                   expected="Require fresh discovery instead of trusting the device path.",
                   require={"stop": "medium: medium-replaced", **NOTHING, "reason": "STOP at medium: medium-replaced: sr0 has another "
                            "medium now, with the identity 2001-01-01-00-00-00-00. A new search is needed",
                            "searches": [1, 2], "selectedAgain": "medium: sr0 is the only candidate, with the names sr0. Using /dev/sr0"},
                   observed={**seen, "reason": having(seen["record"], "STOP"), "selected": having(first, "medium: sr0"),
                             "searches": [int(line.split()[1]) for line in again if line.startswith("attempt")],
                             "selectedAgain": again[-1]}, limits=DIRECT)


def everywhere(stream, old: bytes, new: bytes, end: int) -> None:
    """Replace bytes in the directories, which lie before the first large file."""
    stream.seek(0)
    head = stream.read(end)
    if old not in head or len(old) != len(new):
        raise OSError(f"the ISO is laid out in another way: {old!r}")
    stream.seek(0)
    stream.write(head.replace(old, new))


def payload_faults(cases):
    with Lab(cases) as lab:
        place, written = lab.files[PAYLOAD], lab.files[DIGEST]
        head = min(row["start"] for row in lab.files.values() if row["bytes"] > 1 << 20)

        def renamed(stream):
            everywhere(stream, b"NM\x11\x01\x00airootfs.sfs", b"NM\x11\x01\x00airootfs.old", head)

        def cut(stream):
            stream.truncate(place["start"] + place["bytes"] // 2)

        def short(stream):
            size = place["bytes"]
            everywhere(stream, struct.pack("<I", size) + struct.pack(">I", size),
                       struct.pack("<I", 1 << 20) + struct.pack(">I", 1 << 20), head)

        def altered(stream):
            stream.seek(place["start"] + place["bytes"] // 2)
            byte = stream.read(1)[0]
            stream.seek(-1, 1)
            stream.write(bytes([byte ^ 1]))

        def foreign(stream):
            stream.seek(place["start"])
            stream.write(b"none")
            stream.seek(place["start"])
            digest = hashlib.sha512(stream.read(place["bytes"])).hexdigest()
            stream.seek(written["start"])
            stream.write(digest.encode())

        fits = {"medium": "medium: opened /dev/sr0, the same as selected"}
        for name, change, criterion, situation, expected, stage, says in (
                ("no-payload", renamed, "OSB-147/no-payload", "Take only the packed root's name off a copy.",
                 "Report the absent payload while retaining the successful volume match.", "payload: missing-payload",
                 f"the medium on /dev/sr0 fits, but it has no {PAYLOAD}"),
                ("cut-medium", cut, "OSB-148/cut-medium", "Cut a copy in the middle of the packed root.",
                 "Classify incomplete input separately from an incorrect full-length digest.", "contents: incomplete-payload",
                 "/dev/sr0 stopped giving data before the end of the packed root"),
                ("short-file", short, "OSB-148/short-file", "Let the directory of a copy name only 1 MiB of the packed root.",
                 "Classify incomplete input separately from an incorrect full-length digest.", "contents: incomplete-payload",
                 r"1048576 bytes are there, and the packed root has \d+"),
                ("altered-byte", altered, "OSB-148/altered-byte", "Change one bit in the middle of the packed root of a copy.",
                 "An incorrect digest over the full length is reported as such.", "contents: wrong-payload",
                 f"all {place['bytes']} bytes were read, and have the digest"),
                ("other-format", foreign, "OSB-149/other-format", "Give a copy a root of an unknown format, with a record that fits.",
                 "Stop at format selection without requesting disk initialization.", "format: unsupported-format",
                 "is what was recorded, but starts with 6e6f6e65, and only SquashFS can be mounted")):
            with lab.copy(change) as medium, lab.start(name, iso=medium) as vm:
                seen = lab.stopped(vm)
            seen |= lab.unchanged() | {"reason": bool(re.search(says, having(seen["record"], "STOP") or "")),
                                       "medium": having(seen["record"], "medium: opened"),
                                       "checked": having(seen["record"], "contents:") is not None}
            cases.case(criterion, situation, expected=expected, observed=seen, limits=COPY,
                       require={"stop": stage, "reason": True, **NOTHING, **fits, "checked": name == "other-format"})


def corrected(cases):
    """Stop at the last stage, take the cause away and leave the shell: the start begins again and has to succeed."""
    with Lab(cases) as lab:
        for name, append, situation in (("corrected", "", "Ask for a memory layer of an impossible size."),
                                        ("corrected-in-memory", "copytoram=y", "The same with the root copied to memory.")):
            with lab.start(name, f"cow_spacesize=none {append}", iso=lab.iso) as vm:
                seen = lab.stopped(vm)
                loops = lab.early(vm, "losetup --list --noheadings | grep -c .")
                lab.early(vm, "sed -i '/^cow_spacesize=/d' /tmp/cmdline")
                vm.send("exit\r")
                cases.log_in(vm)
                lines = record(cases.ask(vm, f"cat {RECORD}"))
                copies = cases.ask(vm, "grep -c ' /run/archiso/copytoram ' /proc/mounts")
            cases.case(f"SYS-005/{name}", f"{situation} Then take the setting away and leave the shell.",
                       expected="The stop leaves nothing behind, and the second search starts the system.",
                       require={"stop": "root: no-memory-layer", **NOTHING, "loops": "0", "attempts": 2, "handover": 2,
                                "copies": "1" if append else "0"},
                       observed={**seen, **lab.unchanged(), "loops": loops, "attempts": count(lines, "attempt"), "copies": copies,
                                 "handover": int(re.search(r"attempt (\d+)", having(lines, "handover") or "attempt 0")[1])},
                       limits=DIRECT)


def signature_wanted(cases):
    with Lab(cases) as lab:
        stop(cases, lab, "signature", ("SYS-005/signature-check",), "Ask for the signature check of archiso's own hook, and for a "
             "store on a disk.", "Say that there is no such check, before any device is read.", "options: unsupported-option",
             "verify=y asks for a signature check, and there is none", append="verify=y cow_label=FEROX_010A1", iso=lab.iso)


def failed_handover(cases):
    with Lab(cases) as lab:
        with lab.start("failed-init", "init=/usr/bin/false", iso=lab.iso) as vm:
            end = vm.expect(r"Kernel panic - not syncing: Attempted to kill init![^\n]*", 300 * cases.slow)
            vm.settle(quiet=10, limit=30)
            text = vm.text()
        lines = record(text)
        panics = re.findall(r"(?<!end )Kernel panic - not", text)
        cases.case("OSB-151/failed-init", "Let the first program of the root end at once.",
                   expected="Stop at the documented failure state without cycling through alternate roots.",
                   require={"handovers": 1, "attempts": 1, "panics": 1, "afterwards": [], "started": False, "witnessUnchanged": True},
                   observed={"handovers": count(lines, "handover"), "handover": having(lines, "handover"),
                             "attempts": count(lines, "attempt"), "panics": len(panics),
                             "failure": end[0], "afterwards": record(text[end.end():]), "started": bool(re.search("Welcome to", text)),
                             **lab.unchanged()}, limits=DIRECT)
        with lab.start("no-init", "init=/usr/bin/ferox-absent", iso=lab.iso) as vm:
            seen = lab.stopped(vm)
        cases.case("OSB-151/no-init", "Name a first program that the root does not have.",
                   expected="Stop at the documented failure state, before a handover.",
                   require={"stop": "handover: missing-init", "handovers": 0, "witnessUnchanged": True},
                   observed={**seen, **lab.unchanged()}, limits=DIRECT)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [intact_medium, media_faults, payload_faults, corrected, signature_wanted, failed_handover]))
