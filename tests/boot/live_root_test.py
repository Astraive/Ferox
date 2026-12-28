#!/usr/bin/env python3
"""Start the initramfs of an ISO, follow it to the login, and give it one fault each to see where it stops.

QEMU loads the kernel and the initramfs of the ISO itself, with the command line of its boot entry. So the boot loader is
no part of this, and a copy with a fault starts like the original. One intact start is the control. A disk with a look-alike
root is attached every time. It must stay unused and byte-identical, and so must the drive with the ISO in the intact start.
"""

from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import secrets
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from guest_cases import main
from serial_vm import SerialVM, sha256

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import initramfs, iso_layout  # noqa: E402
from ferox_image.documents import parse_json  # noqa: E402

EARLY_PROMPT = r"\[rootfs [^\]]*\]# "
RECORD, DEVICES = "/run/initramfs/live-root", "/run/initramfs/live-devices"
HOOK = "image/profile/airootfs/etc/initcpio/hooks/ferox-live"
LABEL, OTHER = "FEROX_010A1", "2001-01-01-00-00-00-00"  # the label of the ISO, and an identity that it does not have
OTHER_IMAGE = "0" * 64
STAGES = ["mounts", "entry", "options", "medium", "payload", "contents", "format", "root", "init", "handover", "started"]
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
        self.uuid, self.image = (re.search(rf"{name}=(\S+)", options)[1] for name in ("archisosearchuuid", "ferox.image"))
        self.command = f"{options} loglevel=3 rootdelay=5"  # shorter than the usual 30 seconds
        tree = self.work / "tree/ferox/x86_64"
        tree.mkdir(parents=True)
        (tree / "airootfs.sfs").write_text("a look-alike root\n")
        self.witness = self.work / "witness.img"
        subprocess.run(["mkfs.ext4", "-q", "-L", LABEL, "-d", self.work / "tree", self.witness, "64M"], check=True)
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

    def other_medium(self) -> Path:
        """An ISO with the same label and another identity. Only its start is ever read."""
        path = self.work / "other.iso"
        with self.iso.open("rb") as stream:
            data = stream.read(1 << 20)
        # The identity is when the volume was modified. The disk and its first partition each say it.
        data = data.replace(self.uuid.replace("-", "").encode(), OTHER.replace("-", "").encode())
        with path.open("wb") as stream:
            stream.write(data)
            stream.truncate(self.iso.stat().st_size)
        return path

    @contextmanager
    def copy(self, change=lambda _stream: None):
        """A copy of the ISO that the guest may write to. `change` gets the open file and edits it in place."""
        path = self.work / "copy.iso"
        shutil.copyfile(self.iso, path)
        try:
            with path.open("r+b") as stream:
                change(stream)
            yield path
        finally:
            path.unlink()

    @contextmanager
    def start(self, name: str, append: str = "", disks=None, **options):
        print(f"--- start {name}", flush=True)
        args = self.cases.args
        vm = SerialVM(**{"firmware": args.firmware, "accel": args.accel, "memory": args.memory, "out_dir": args.out / name,
                         "kernel": self.work / "vmlinuz-linux", "initramfs": self.work / "initramfs-linux.img",
                         "append": f"{self.command} {append}", "disks": disks or (self.witness,), **options})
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

    def devices(self, vm) -> list[list[str]]:
        """The hook's table: disk, name, sequence number, sectors, type, identity and label of each device."""
        return [row.split() for row in self.early(vm, f"cat {DEVICES}").splitlines()]

    def replace_mount(self, vm, when: str, then: str) -> None:
        """Let one call of mount do something else, as if the kernel or the program were broken."""
        script = ("#!/usr/bin/ash", 'case " $* " in', f"    {when}) {then} ;;", '    *) exec /usr/bin/mount.real "$@" ;;', "esac")
        self.early(vm, "mv /usr/bin/mount /usr/bin/mount.real; printf '%s\\n' " + " ".join(map(shlex.quote, script))
                   + " >/usr/bin/mount; chmod 755 /usr/bin/mount")

    def unchanged(self) -> dict:
        return {"witnessUnchanged": sha256(self.witness) == self.witness_digest}


NOTHING = {"handovers": 0, "mounted": [], "witnessUnchanged": True}


def record(text: str) -> list[str]:
    return re.findall(r"^live-root [0-9a-f]{8}\.\d+ (.*)$", text, re.MULTILINE)


def trace(text: str) -> dict:
    """The stages of a start as the console showed them. A handover counts only when the root that it names has answered."""
    marks = re.findall(r"live-root ([0-9a-f]{8}\.\d+) (\w+): ([^\n]*)", text)
    handed, started = ([(start, re.findall(r"root (/dev/\w+)", rest)) for start, stage, rest in marks if stage == name]
                       for name in ("handover", "started"))
    return {"starts": sorted({start for start, _, _ in marks}), "stages": list(dict.fromkeys(stage for _, stage, _ in marks)),
            "handover": "none" if not handed else "confirmed" if len(handed) == 1 and handed == started else "attempted",
            "handedOver": handed, "started": started}


def whole_disks(rows: list[list[str]]) -> dict[str, list[str]]:
    """Of each disk: sectors, type, identity and label. The names of the partitions are left out."""
    return {row[0]: row[3:] for row in rows if row[0] == row[1]}


def count(lines: list[str], start: str) -> int:
    return sum(line.startswith(start) for line in lines)


def having(lines: list[str], start: str) -> str | None:
    return next((line for line in lines if line.startswith(start)), None)


def essential(lab) -> dict:
    """What the initramfs of the ISO lacks of the files that the start runs, and whether its hook is the reviewed one."""
    members = initramfs.read_archive((lab.work / "initramfs-linux.img").read_bytes()).members
    commands = parse_json((ROOT / "image/early-boot.json").read_bytes())["commands"]
    return {"missing": [name for name in commands if initramfs.locate_name(members, name) not in members],
            "hook": members["hooks/ferox-live"].content == (ROOT / HOOK).read_bytes()}


def intact_medium(cases):
    with Lab(cases) as lab:
        size, digest = lab.files[PAYLOAD]["bytes"], hashlib.sha512(lab.read(PAYLOAD)).hexdigest()
        similar = lab.work / "similar.img"
        subprocess.run(["mkfs.ext4", "-q", "-L", f"{LABEL[:-1]}2", "-d", lab.work / "tree", similar, "64M"], check=True)
        # A copy that the guest could write to.
        with lab.copy() as stick, lab.start("intact", "break=medium", disks=(lab.witness, similar), iso=stick, usb=True,
                                            usb_writes=True) as vm:
            first = lab.shell(vm)
            before = lab.devices(vm)
            used = lab.early(vm, "cat /proc/mounts").count("/run/archiso")
            vm.send("exit\r")
            _, shell = cases.shell_identity(vm)
            console = trace(vm.text())
            cases.settle(vm)
            lines = record(cases.ask(vm, f"cat {RECORD}"))
            table = [row.split() for row in cases.ask(vm, "cat /proc/mounts").splitlines()]
            running = cases.ask(vm, "cat /proc/sys/kernel/random/boot_id")
            volatile(cases, vm)
            vm.cut_power()
            unwritten = sha256(stick) == cases.iso_sha256
        mounts = {row[1]: row for row in table}
        media = [row for row in before if row[5] == lab.uuid]
        selected, opened = having(first, "medium: sda"), having(lines, "medium: opened")
        payload, contents, root = (having(lines, f"{stage}: ") for stage in ("payload", "contents", "root"))
        from_disks = sorted(row[0] for row in table if re.match(r"/dev/(sd|sr|vd)", row[0]))
        start = f"{running[:8]}.1"

        def case(criterion, situation, expected, require, observed, limits=DIRECT):
            cases.case(criterion, situation, expected=expected, require=require, observed=observed, limits=limits)

        case("SYS-004/expected-medium", "Read the initramfs of the ISO, and start it with the medium that its boot entry names.",
             "It has the essential files, and hands over with this medium. No other storage is written.",
             {"missing": [], "hook": True, "opened": "medium: opened /dev/sda1, the same as selected", "handover": "confirmed",
              "mediumUnchanged": True, "witnessUnchanged": True},
             {**essential(lab), "opened": opened, "handover": console["handover"], "mediumUnchanged": unwritten, **lab.unchanged()})
        case("OSB-129/whole-trace", "Read the stages of a whole start from the serial console.",
             "Each stage carries the same boot attempt identity.",
             {"starts": [start], "stages": STAGES, "handover": "confirmed"}, console)
        case("OSB-131/one-request", "Start with the boot entry of the ISO.",
             "Return one normalized request containing both identities.",
             {"request": f"options: the request is the medium {lab.uuid} with the root {PAYLOAD} of the image {lab.image}",
              "recordBesideTheRoot": lab.image, "compared": True},
             {"request": having(first, "options:"), "bootEntry": lab.command,
              "recordBesideTheRoot": lab.read(DIGEST).decode().partition("# image ")[2].strip(),
              "compared": payload.endswith(f", of the image {lab.image}")},
             (*DIRECT, "The identity of the image is made of the inputs of its build. The digest of the packed root is only known "
                       "later and is read from the medium, see OSB-137."))
        case("OSB-143/one-medium", "Attach the ISO as a USB drive beside two unrelated disks.",
             "Inventory records one eligible medium.", {"eligible": ["sda"], "unrelated": ["vda", "vdb"]},
             {"eligible": sorted({row[0] for row in media}),
              "unrelated": sorted({row[0] for row in before} - {row[0] for row in media}), "devices": before})
        case("OSB-135/similar-label", f"Attach a disk labelled {LABEL[:-1]}2 beside the ISO, whose label is {LABEL}. Both have a root "
             "at the same place.", "Only the approved medium proceeds to payload lookup.",
             {"payload": f"payload: {PAYLOAD} of the medium {lab.uuid} on /dev/sda1, {size} bytes, of the image {lab.image}", "mountedDisks": ["/dev/sda1"],
              "similar": f"{LABEL[:-1]}2"},
             {"payload": payload, "mountedDisks": from_disks, "similar": whole_disks(before)["vdb"][-1]})
        aliases = {"names": ["sda", "sda1"], "selected": "medium: sda is the only candidate, with the names sda sda1. Using "
                                                         "/dev/sda1", "mountedBefore": 0}
        for criterion, expected in (("OSB-133/two-names", "Resolve one physical candidate with both aliases recorded."),
                                    ("OSB-144/two-names", "Only one underlying object is selected.")):
            case(criterion, "Look at a USB drive that shows the same file system as a disk and as its first partition.", expected,
                 aliases, {"names": [row[1] for row in media], "selected": selected, "mountedBefore": used, "devices": before})
        case("OSB-145/held-identity", "Leave the selected medium in place until it is opened.",
             "Open succeeds against the same recorded device.",
             {"opened": "medium: opened /dev/sda1, the same as selected", "source": "/dev/sda1"},
             {"selected": selected, "opened": opened, "source": mounts["/run/archiso/bootmnt"][0]})
        case("OSB-146/stable-medium", "Look at all devices again before the payload is opened.",
             "The identity remains equal to the captured selection.",
             {"opened": "medium: opened /dev/sda1, the same as selected", "attempts": 1, "stops": 0},
             {"opened": opened, "captured": [row for row in before if row[0] == "sda"], "attempts": count(lines, "entry"),
              "stops": count(lines, "STOP")})
        case("OSB-136/named-payload", "Resolve the packed root within the selected medium.",
             "Capture its inventory identity before mounting.",
             {"payload": f"payload: {PAYLOAD} of the medium {lab.uuid} on /dev/sda1, {size} bytes, of the image {lab.image}", "beforeMount": True},
             {"payload": payload, "beforeMount": lines.index(payload) < lines.index(root)})
        case("OSB-147/named-payload", "Look for the packed root on the selected medium.", "The expected payload is located.",
             {"payload": f"payload: {PAYLOAD} of the medium {lab.uuid} on /dev/sda1, {size} bytes, of the image {lab.image}"}, {"payload": payload})
        damage_only = (*DIRECT, "The digest it is compared with lies on the same medium, so it shows damage only.")
        recorded = f"contents: {size} bytes with the recorded digest sha512:{digest}"
        case("OSB-137/recorded-digest", "Read the digest from the record beside the packed root, and the root to its end.",
             "Verify the stored bytes before accepting the live root.",
             {"contents": recorded, "record": digest, "beforeMount": True},
             {"contents": contents, "record": lab.read(DIGEST).split()[0].decode(),
              "beforeMount": lines.index(contents) < lines.index(root)}, damage_only)
        case("OSB-148/complete-read", "Read the packed root to its end in the guest.", "Confirm the observed size and digest.",
             {"contents": recorded}, {"contents": contents}, damage_only)
        base = mounts[LOWER]
        case("OSB-138/read-only-base", "Mount the verified root at its place.", "Record the mounted source, format and read-only state.",
             {"recorded": True, "mounted": ["/dev/loop0", "squashfs", True]},
             {"recorded": root.startswith(f"root: {base[0]} squashfs ro,"), "root": root,
              "mounted": [base[0], base[2], "ro" in base[3].split(",")]})
        case("OSB-149/approved-format", "Mount the packed root with the kernel's SquashFS reader.",
             "The read-only mount checkpoint is reached.", {"format": "format: SquashFS", "mounted": "squashfs", "readOnly": True},
             {"format": having(lines, "format"), "mounted": base[2], "readOnly": "ro" in base[3].split(","), "checkpoint": root})
        layers = dict(option.split("=", 1) for option in mounts["/"][3].split(",") if "=" in option)
        memory = mounts["/run/archiso/cowspace"]
        case("OSB-139/two-sources", "Look at what the running root is made of.", "Show distinct immutable and writable sources.",
             {"root": ["overlay", LOWER, UPPER], "immutable": ["squashfs", "ro"], "writable": ["tmpfs", "rw"]},
             {"root": [mounts["/"][2], layers.get("lowerdir"), layers.get("upperdir")],
              "immutable": [base[2], base[3].split(",")[0]], "writable": [memory[2], memory[3].split(",")[0]],
              "recorded": [line for line in lines if line.startswith("root: ")]})
        first_program = having(lines, "init: ")
        case("OSB-140/first-program", "Check the first program of the mounted root.",
             "Record the resolved program and required runtime interpreter.",
             {"init": "init: /sbin/init (/usr/lib/systemd/systemd), needs /lib64/ld-linux-x86-64.so.2 "
                      "(/usr/lib/ld-linux-x86-64.so.2)"}, {"init": first_program})
        case("OSB-141/both-markers", "Compare the last line of the initramfs with the first one of the root.",
             "Both markers refer to the selected root on one attempt.",
             {"handedOver": [[start, [base[0]]]], "started": [[start, [base[0]]]], "handover": "confirmed"}, console)
        case("OSB-151/one-handover", "Start the intact ISO to a login.", "Capture a single accepted handoff.",
             {"handovers": 1, "starts": [start], "firstProgram": "systemd"},
             {"handovers": count(lines, "handover"), "starts": console["starts"], "handover": having(lines, "handover"),
              "firstProgram": shell["firstProgram"]})
        case("OSB-142/live-shell", "Ask the shell behind the login prompt a fresh question, and what it runs on.",
             "Correlate the response to the target userspace and current root.",
             {"liveSystem": True, "firstProgram": "systemd", "root": "airootfs overlay", "handover": "confirmed"},
             {**shell, "handover": console["handover"]})
        for criterion, situation, expected, require, observed in cases.volatile:
            case(criterion, situation, expected, {**require, "witnessUnchanged": True, "mediumUnchanged": True},
                 {**observed, **lab.unchanged(), "mediumUnchanged": unwritten})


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


def stop(cases, lab, name, criteria, situation, stage, says, *, limits=DIRECT, append="", act=None, also=None, more=None, **options):
    """One start that has to stop at `stage`, with a sentence that matches `says`.

    `criteria` has what each criterion expects of it. `act` changes the machine or the initramfs after the medium was
    selected. `also` looks at more things in the shell after the stop, which have to be as in `more`.
    """
    with lab.start(name, f"break=medium {append}" if act else append, **options) as vm:
        if act:
            lab.shell(vm)
            act(vm)
            vm.send("exit\r")
        seen = lab.stopped(vm)
        if also:
            seen |= also(vm)
    seen |= lab.unchanged() | {"reason": bool(re.search(says, having(seen["record"], "STOP") or ""))}
    for criterion, expected in criteria.items():
        cases.case(criterion, situation, expected=expected, observed=seen, limits=limits,
                   require={"stop": stage, "reason": True, **NOTHING, **(more or {})})


def media_faults(cases):
    with Lab(cases) as lab:
        stop(cases, lab, "no-medium", {
            "OSB-143/no-medium": "Report no candidates rather than an unsupported file system.",
            "SYS-005/missing-medium": "Name the unresolved stage, without a handover."}, "Attach only the unrelated disk.",
             "medium: no-medium", f"no candidate within 5 seconds: none of 1 devices has the identity {lab.uuid}")
        stop(cases, lab, "two-media", {
            "OSB-144/two-media": "Require disambiguation without mounting either as the live root.",
            "SYS-005/two-media": "Name the unresolved stage, without a handover."},
             "Attach the ISO as a disc and a clone of it as a USB drive.", "medium: ambiguous-medium",
             "sda sr0 have the same identity. None is used", iso=lab.iso, usb_drive=lab.iso)
        stop(cases, lab, "unplugged", {
            "OSB-145/unplugged": "Report loss of the selected source rather than trying its neighbor."},
             "Unplug the USB drive after it was selected and before it is opened.", "medium: medium-lost",
             "sda with the selected medium is gone. No other device is used", iso=lab.iso, usb=True,
             act=lambda vm: vm.unplug_medium())

        other = lab.other_medium()
        stop(cases, lab, "other-medium", {
            "SYS-004/other-medium": "Report precisely that the root's medium is missing, and hand nothing over."},
             "Start with an ISO that has the expected label and another identity.", "medium: no-medium",
             f"none of 2 devices has the identity {lab.uuid}", iso=other,
             also=lambda vm: {"attached": whole_disks(lab.devices(vm)).get("sr0", [None] * 4)[2:]}, more={"attached": [OTHER, LABEL]})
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
                            f"medium now, with the identity {OTHER}. A new search is needed",
                            "searches": [1, 2], "selectedAgain": "medium: sr0 is the only candidate, with the names sr0. Using /dev/sr0"},
                   observed={**seen, "reason": having(seen["record"], "STOP"), "selected": having(first, "medium: sr0"),
                             "searches": [int(line.split()[2]) for line in again if line.startswith("entry")],
                             "selectedAgain": again[-1]}, limits=DIRECT)


def many_devices(cases):
    """Two media in both orders, and a drive that says nothing about itself."""
    with Lab(cases) as lab:
        other, seen, tables = lab.other_medium(), [], []
        with lab.copy() as approved:
            for name, media in (("one-order", (approved, other)), ("reversed-order", (other, approved))):
                with lab.start(name, "break=medium", disks=(*media, lab.witness)) as vm:
                    first = lab.shell(vm)
                    tables.append(whole_disks(lab.devices(vm)))
                    vm.send("exit\r")
                    vm.expect(r"live-root \S+ handover: [^\n]*", 300 * cases.slow)
                    lines = record(vm.text())
                    vm.cut_power()
                seen.append({"selected": re.findall(r"^medium: (\w+) is the only candidate", "\n".join(first), re.MULTILINE),
                             "payloads": [line.split(" bytes")[0].rpartition(",")[0] for line in lines if line.startswith("payload")]})
            unchanged = {"mediaUnchanged": sha256(approved) == cases.iso_sha256, **lab.unchanged()}
        cases.case("OSB-132/both-orders", "Attach the ISO and an ISO with another identity to two controllers, and then the other way "
                   "round.", expected="Enumerate the same device identities before selection.",
                   require={"sameIdentities": True, "selected": [["vda"], ["vdb"]], "identities": [lab.uuid, lab.uuid]},
                   observed={"sameIdentities": sorted(tables[0].values()) == sorted(tables[1].values()),
                             "selected": [item["selected"] for item in seen],
                             "identities": [table[item["selected"][0]][2] for table, item in zip(tables, seen) if item["selected"]],
                             "tables": tables}, limits=DIRECT)
        cases.case("OSB-133/same-label", "Attach two different ISOs with the same label.",
                   expected="Keep them distinct for subsequent ambiguity checks.",
                   require={"identities": {"vda": lab.uuid, "vdb": OTHER}, "labels": [LABEL, LABEL]},
                   observed={"identities": {disk: tables[0].get(disk, [None] * 4)[2] for disk in ("vda", "vdb")},
                             "labels": [tables[0].get(disk, [None])[-1] for disk in ("vda", "vdb")], "table": tables[0]}, limits=DIRECT)
        cases.case("OSB-135/expected-label", "Give an unrelated ISO the expected label but not the identity, in the first place.",
                   expected="Keep the unrelated volume unselected.",
                   require={"payloads": [f"payload: {PAYLOAD} of the medium {lab.uuid} on /dev/vdb1"], "unrelated": [OTHER, LABEL],
                            "mediaUnchanged": True, "witnessUnchanged": True},
                   observed={"payloads": seen[1]["payloads"], "unrelated": tables[1].get("vda", [None] * 4)[2:], **unchanged},
                   limits=DIRECT)

        blank = lab.work / "blank.img"
        with blank.open("wb") as stream:
            stream.truncate(4 << 20)

        def early_shell(vm):
            """Give the shell of the initramfs the prompt of the live user, and look at it as at every login."""
            row = next(row for row in lab.devices(vm) if row[1] == "vda")
            vm.send("PS1='[live@ferox ~]$ '\r")
            _, shell = cases.shell_identity(vm)
            return {"firstDevice": row[4:], "shell": shell, "liveSystem": shell["liveSystem"], "samePrompt": True}

        stop(cases, lab, "blank", {
            "OSB-132/blank-drive": "Mark it unresolved rather than selecting the first visible device.",
            "OSB-142/early-shell": "Reject it as a target shell when the root identity is absent."},
             "Attach a blank drive first and a disk with another file system second, and no medium. Then give the shell of the "
             "initramfs the prompt of the live user.", "medium: no-medium", "none of 2 devices has the identity",
             disks=(blank, lab.witness), also=early_shell,
             more={"firstDevice": ["unresolved", "-", "-"], "samePrompt": True, "liveSystem": False})


def boot_entries(cases):
    """Boot entries that contradict themselves."""
    with Lab(cases) as lab:
        def untouched(vm):
            return {"devicesListed": lab.early(vm, f"test -e {DEVICES} && echo yes || echo no")}

        stop(cases, lab, "two-selectors", {"OSB-131/two-selectors": "Stop before device enumeration and report the conflict."},
             "Give the boot entry a second identity.", "options: conflicting-selectors",
             f"the boot entry says archisosearchuuid={OTHER} archisosearchuuid={lab.uuid}", append=f"archisosearchuuid={OTHER}",
             iso=lab.iso, also=untouched, more={"devicesListed": "no"})
        stop(cases, lab, "two-images", {"OSB-131/two-images": "Stop before device enumeration and report the conflict."},
             "Give the boot entry the root of a second image.", "options: conflicting-selectors",
             f"the boot entry says ferox.image={OTHER_IMAGE} ferox.image={lab.image}|the boot entry says ferox.image={lab.image} "
             f"ferox.image={OTHER_IMAGE}", append=f"ferox.image={OTHER_IMAGE}", iso=lab.iso, also=untouched, more={"devicesListed": "no"})
        stop(cases, lab, "named-root", {"OSB-131/named-root": "Stop before device enumeration and report the conflict."},
             "Let the boot entry also name a root by a device that does not exist.", "options: conflicting-selectors",
             "the boot entry says root=/dev/nvme9n1p2 and archisosearchuuid=", append="root=/dev/nvme9n1p2", iso=lab.iso, also=lambda vm: {
                 **untouched(vm), "waitedForIt": "Waiting" in vm.text()}, more={"devicesListed": "no", "waitedForIt": False})
        stop(cases, lab, "signature", {"SYS-005/signature-check": "Say that there is no such check, before any device is read."},
             "Ask for the signature check of archiso's own hook.", "options: unsupported-option",
             "verify=y asks for a signature check, and there is none", append="verify=y", iso=lab.iso, also=untouched,
             more={"devicesListed": "no"})


def late_media(cases):
    with Lab(cases) as lab:
        with lab.start("in-time", "break=medium rootdelay=90", later=lab.iso) as vm:
            vm.expect(r"live-root \S+ medium: not there yet, waiting for at most 90 seconds", 300 * cases.slow)
            time.sleep(3)
            vm.plug_medium()
            lines = lab.shell(vm)
        there = re.fullmatch(r"medium: there after (\d+) of at most 90 seconds", having(lines, "medium: there") or "")
        cases.case("OSB-134/in-time", "Plug the USB drive with the ISO in while the start waits for it.",
                   expected="Resume selection and record the observed arrival stage.",
                   require={"arrivedInTime": True, "attempts": 1, "selected": "medium: sda is the only candidate"},
                   observed={"arrivedInTime": bool(there) and 2 < int(there[1]) < 90, "arrival": there and there[0],
                             "attempts": count(lines, "entry"),
                             "selected": (having(lines, "medium: sda") or "").partition(",")[0], "timeline": lines}, limits=DIRECT)

        def too_late(vm):
            """Plug it in after the stop. Only leaving the shell begins a new search."""
            vm.plug_medium()
            time.sleep(5 * cases.slow ** 0.5)
            waiting = record(lab.early(vm, f"cat {RECORD}"))
            vm.send("exit\r")
            vm.expect(r"live-root \S+\.2 handover: ", 300 * cases.slow)
            return {"searchesByItself": count(waiting, "entry"), "afterExit": "handover", "inventory": count(waiting, "device ")}

        stop(cases, lab, "too-late", {
            "OSB-134/too-late": "Stop with the configured budget and final inventory rather than hanging."},
             "Hold the USB drive back until the 5 seconds of rootdelay are over. Then plug it in and leave the shell.",
             "medium: no-medium", "no candidate within 5 seconds: none of 1 devices", later=lab.iso, also=too_late,
             more={"searchesByItself": 1, "afterExit": "handover", "inventory": 1})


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

        def other_image(stream):
            """The record of another image: the digest fits, and the name does not."""
            stream.seek(written["start"])
            text = stream.read(written["bytes"])
            stream.seek(written["start"])
            stream.write(text.replace(lab.image.encode(), OTHER_IMAGE.encode()))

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

        incomplete = "Classify incomplete input separately from an incorrect full-length digest."
        fits = {"medium": "medium: opened /dev/sr0, the same as selected"}
        for name, change, criteria, situation, stage, says in (
                ("no-payload", renamed, {
                    "OSB-136/only-on-the-neighbour": "Report it missing on the selected volume without searching another root.",
                    "OSB-147/no-payload": "Report the absent payload while retaining the successful volume match."},
                 "Take only the packed root's name off a copy. The unrelated disk has a file of that name.", "payload: missing-payload",
                 f"the medium on /dev/sr0 fits, but it has no {PAYLOAD}"),
                ("other-image", other_image, {
                    "OSB-131/other-image": "Refuse a root that belongs to another image than the boot entry asks for."},
                 "Let the record beside the packed root of a copy name another image.", "payload: other-root",
                 f"{PAYLOAD} is the root of the image {OTHER_IMAGE}, and the boot entry asks for the image {lab.image}"),
                ("cut-medium", cut, {"OSB-148/cut-medium": incomplete}, "Cut a copy in the middle of the packed root.", "contents: incomplete-payload",
                 "/dev/sr0 stopped giving data before the end of the packed root"),
                ("short-file", short, {"OSB-148/short-file": incomplete}, "Let the directory of a copy name only 1 MiB of the packed root.",
                 "contents: incomplete-payload",
                 r"1048576 bytes are there, and the packed root has \d+"),
                ("altered-byte", altered, {
                    "OSB-137/other-bytes": "Reject the content and retain the failed identity check.",
                    "OSB-148/altered-byte": "An incorrect digest over the full length is reported as such."},
                 "Change one bit in the middle of the packed root of a copy.", "contents: wrong-payload",
                 f"all {place['bytes']} bytes were read, and have the digest"),
                ("other-format", foreign, {
                    "OSB-149/other-format": "Stop at format selection without requesting disk initialization."},
                 "Give a copy a root of an unknown format, with a record that fits.", "format: unsupported-format",
                 "is what was recorded, but starts with 6e6f6e65, and only SquashFS can be mounted")):
            with lab.copy(change) as medium, lab.start(name, iso=medium) as vm:
                seen = lab.stopped(vm)
            seen |= lab.unchanged() | {"reason": bool(re.search(says, having(seen["record"], "STOP") or "")),
                                       "medium": having(seen["record"], "medium: opened"),
                                       "checked": having(seen["record"], "contents:") is not None}
            for criterion, expected in criteria.items():
                cases.case(criterion, situation, expected=expected, observed=seen, limits=COPY,
                           require={"stop": stage, "reason": True, **NOTHING, **fits, "checked": name == "other-format"})


def broken_roots(cases):
    """The packed root is right, but the kernel or a program of the initramfs does something else with it."""
    mock = (*DIRECT, "A stand-in for the mount program made the fault, after the medium was selected.")
    with Lab(cases) as lab:
        stop(cases, lab, "writable-base", {"OSB-138/writable-mount": "Reject the resulting state before control transfer."},
             "Let the mount of the packed root report success, and leave a writable file system at its place.", "root: writable-base",
             "the packed root is not mounted read-only: none tmpfs rw", limits=mock, iso=lab.iso,
             act=lambda vm: lab.replace_mount(vm, '*" squashfs "*', f"exec /usr/bin/mount.real --mkdir -t tmpfs none {LOWER}"))
        with lab.copy() as stick:
            stop(cases, lab, "no-memory", {"OSB-139/no-memory": "Stop without writing to the source medium or adjacent disk."},
                 "Take the memory file system away that would hold the changes.", "root: no-memory-layer",
                 "changes cannot be kept in memory, and nothing else may take them", limits=mock, iso=stick, usb=True, usb_writes=True,
                 act=lambda vm: lab.replace_mount(vm, '*" cowspace "*', "echo \"mount: unknown filesystem type 'tmpfs'\" >&2; exit 32"),
                 also=lambda vm: {"mediumUnchanged": vm.cut_power() is None and sha256(stick) == cases.iso_sha256},
                 more={"mediumUnchanged": True})
        stop(cases, lab, "no-interpreter", {
            "OSB-140/no-interpreter": "Report an incomplete final root and retain early-stage diagnostics."},
             "Remove the loader of every program from the mounted root.", "init: incomplete-root",
             "/sbin/init needs /lib64/ld-linux-x86-64.so.2, and the root has none that can be started", limits=mock, iso=lab.iso,
             act=lambda vm: lab.replace_mount(vm, '*" overlay "*', '/usr/bin/mount.real "$@" && rm "$(readlink -f '
                                                                 '/sysroot/lib64/ld-linux-x86-64.so.2)"'),
             also=lambda vm: {"stagesKept": trace(lab.early(vm, f"cat {RECORD}"))["stages"]}, more={"stagesKept": [*STAGES[:8], "cleanup"]})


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
                       require={"stop": "root: no-memory-layer", **NOTHING, "loops": "0", "attempts": 2, "starts": 2,
                                "copies": "1" if append else "0"},
                       observed={**seen, **lab.unchanged(), "loops": loops, "attempts": count(lines, "entry"), "copies": copies,
                                 "starts": len(trace(vm.text())["starts"])},
                       limits=DIRECT)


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
                             "attempts": count(lines, "entry"), "panics": len(panics),
                             "failure": end[0], "afterwards": record(text[end.end():]), "started": bool(re.search("Welcome to", text)),
                             **lab.unchanged()}, limits=DIRECT)
        ended = trace(text)
        cases.case("OSB-141/ended-early", "Let the first program of the root end before it can say anything.",
                   expected="Distinguish attempted handoff from confirmed startup.",
                   require={"handover": "attempted", "started": [], "stages": STAGES[:-1], "panics": 1},
                   observed={**ended, "panics": len(panics)}, limits=DIRECT)
        with lab.start("suppressed", "systemd.mask=ferox-live-started.service", iso=lab.iso) as vm:
            cases.log_in(vm)
            seen = trace(vm.text())
        cases.case("OSB-129/suppressed", "Suppress the last marker, the one of the started root. The system starts to a login.",
                   expected="Keep handoff unconfirmed even if earlier stages completed.",
                   require={"handover": "attempted", "started": [], "stages": STAGES[:-1]}, observed=seen, limits=DIRECT)
        with lab.start("no-init", "init=/usr/bin/ferox-absent", iso=lab.iso) as vm:
            seen = lab.stopped(vm)
        cases.case("OSB-151/no-init", "Name a first program that the root does not have.",
                   expected="Stop at the documented failure state, before a handover.",
                   require={"stop": "init: missing-init", **NOTHING},
                   observed={**seen, **lab.unchanged()}, limits=DIRECT)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [intact_medium, media_faults, many_devices, boot_entries, late_media, payload_faults,
                                      broken_roots, corrected, failed_handover]))
