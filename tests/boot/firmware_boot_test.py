#!/usr/bin/env python3
"""Follow one ISO from its firmware to a fresh shell: the entry that the firmware picks, the handoffs, the root, and a second cold start.

Each start goes through the firmware and the medium's own boot loader, as an optical disc or as a USB drive. A fault is made in a
disposable copy of the ISO, and the unchanged ISO is the control. With UEFI, every start gets a variable store that this test
copied from the template and compared with it. --firmware bios answers OSB-265 to OSB-270, --firmware uefi OSB-271 to OSB-278.
"""
import base64
from contextlib import contextmanager
import json
import mmap
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import time

import attempts
import cold_start
from guest_cases import main
from live_state_test import BASE, make_home_disk
from live_use_test import manifest, pacman
import media_check
from serial_vm import OVMF, SerialVM, sha256
import trace_view

from ferox_image import boot_path, candidate, iso_layout  # the tests above have made them available
from ferox_image.documents import parse_json
from ferox_image.iso_layout import SECTOR

COPY = ("The medium was a disposable copy of the ISO with the described change.",)
MADE_UP = ("The contrast was judged on the machine that runs the test. No guest was started for it.",)
SCOPE = {"bios": ("BIOS only. It says nothing about UEFI, an installed system or a physical computer.",),
         "uefi": ("Ordinary UEFI with Secure Boot off only. No signature was checked, and no physical computer was used.",)}
ENTRIES = {"bios": ("/boot/syslinux/syslinux.cfg", r"^MENU LABEL (.+)$"), "uefi": ("/loader/entries/01-ferox.conf", r"^title +(.+)$")}
INITRD = {"bios": b"INITRD /ferox/boot/x86_64/", "uefi": b"initrd   /ferox/boot/x86_64/"}
EFIVARS = "/sys/firmware/efi/efivars"
GLOBAL, LOADER = "8be4df61-93ca-11d2-aa0d-00e098032b8c", "4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
ROUTE = {"optical": "Booting from DVD/CD...", "usb": "Booting from Hard Disk..."}  # SeaBIOS on its debug port
FALLBACK = b"BOOTX64 EFI"  # the short name of \EFI\BOOT\BOOTX64.EFI in a directory of FAT


class Resumed(SerialVM):
    """A machine that takes over the saved memory of another one, instead of starting."""

    def __init__(self, state, **options):
        super().__init__(**options)
        self.state = state

    def _command(self, qemu, serial_fd, qmp_fd):
        return [*super()._command(qemu, serial_fd, qmp_fd), "-incoming", f"exec:cat {shlex.quote(str(self.state))}"]

    def _start(self, control):
        super()._start(control)
        end = time.monotonic() + 300
        while (status := self.guest_status()) != "running":
            if status is None or time.monotonic() > end:
                raise OSError(f"the saved guest did not go on: {status}")
            if status == "paused":  # as it was saved
                self._qmp.execute("cont")
            time.sleep(0.2)


def save(vm, state, timeout):
    """Stop a guest and write everything it knows to a file."""
    vm._qmp.execute("stop")
    vm._qmp.execute("migrate", uri=f"exec:cat >{shlex.quote(str(state))}")
    end = time.monotonic() + timeout
    while (status := vm._qmp.execute("query-migrate").get("status")) != "completed":
        if status in ("failed", "cancelled") or time.monotonic() > end:
            raise OSError(f"the guest's state could not be saved: {status}")
        time.sleep(0.5)


class Firmware:
    """Starts through the firmware, and what each of them left."""

    def __init__(self, cases):
        self.cases, self.name, self.runs = cases, cases.args.firmware, {}
        self.iso, self.limits = cases.args.iso, SCOPE[cases.args.firmware]
        name, pattern = ENTRIES[self.name]
        self.entry = re.search(pattern, self.read(name).decode(), re.MULTILINE)[1].strip()  # what the loader's menu shows
        if self.name == "uefi":
            self.code, self.template = next(map(Path, pair) for pair in OVMF if all(map(os.path.exists, pair)))
            self.stores = {"code": sha256(self.code), "template": sha256(self.template)}

    def read(self, name: str) -> bytes:
        place = iso_layout.files(self.iso)[0][name]
        with self.iso.open("rb") as stream:
            stream.seek(place["start"])
            return stream.read(place["bytes"])

    @contextmanager
    def start(self, name, machine=None, store=None, **options):
        """A machine whose variable store, if it has one, was looked at before the start and stays until the case is over."""
        cases, run = self.cases, {}
        self.runs[name] = run
        cases.route = "usb" if options.get("usb") else "optical"
        if self.name == "uefi":
            path = store or cases.args.out / f"{name}.variables.fd"
            if store is None:
                shutil.copyfile(self.template, path)
            run |= {"store": path, "variables": {"before": sha256(path), "template": self.stores["template"]}}
            options["variables"] = path
        if machine:
            print(f"--- resume {name}", flush=True)
            vm = machine(**{"iso": self.iso, "firmware": self.name, "accel": cases.args.accel, "memory": cases.args.memory, "out_dir": cases.args.out / name, **options})
            cases.identity = vm.identity
        else:
            vm = cases.boot(name, **options)
        try:
            with vm:
                run["command"] = json.loads((vm.out_dir / "qemu-command.json").read_text(encoding="utf-8"))
                yield vm
        finally:
            trace = cases.args.out / name / "transcript.jsonl"
            if trace.exists():
                run |= {"trace": trace.read_bytes(), "session": vm.session}
                run["classification"] = attempts.classify(run["trace"])

    def route(self, vm):
        """Wait for the firmware's own word that it starts this medium. SeaBIOS tells it to its debug port only."""
        if self.name == "bios":
            end = vm.elapsed() + 60 * self.cases.slow
            while ROUTE[self.cases.route] not in vm.firmware_log():
                if vm.elapsed() > end:
                    return
                time.sleep(0.05)
            vm.note("checkpoint: firmware-route")

    def enter(self, name, vm):
        """Come to the shell, prove it, and write down which start this is."""
        self.route(vm)
        run, answer = self.runs[name], self.cases.log_in(vm)
        run |= {"answer": answer.expected, "bootId": self.cases.ask(vm, "cat /proc/sys/kernel/random/boot_id"),
                "machineId": self.cases.ask(vm, "cat /etc/machine-id")}
        return run

    def forget(self, *names):
        for name in names:
            if store := self.runs[name].get("store"):
                store.unlink(missing_ok=True)

    def variable(self, vm, name, vendor) -> bytes | None:
        text = self.cases.ask(vm, f"base64 -w0 {EFIVARS}/{name}-{vendor} 2>/dev/null")
        try:
            return base64.b64decode(text, validate=True)[4:] or None  # without the attributes
        except ValueError:
            return None

    def text(self, vm, name) -> str:
        return (self.variable(vm, name, LOADER) or b"").decode("utf-16-le", "replace").rstrip("\0")


def times(run) -> dict[str, float]:
    return {row["stage"]: row["seconds"] for row in run["classification"]["stages"] if "seconds" in row}


def shown_at(run, text) -> float | None:
    """When the console first showed a text."""
    return next((time for time, kind, line in trace_view.lines(trace_view.events(run["trace"])[0]) if kind == "rx" and text in line), None)


def ended(run) -> dict:
    found = run["classification"]
    return {"outcome": found["outcome"], "last": found["lastConfirmed"], "stage": found["failure"] and found["failure"]["stage"],
            "said": found["failure"] and found["failure"]["text"][:160], "answered": any(
                row["stage"] == "answer" and row["state"] != "not reached" and row["state"] != "unknown" for row in found["stages"])}


def handoff(boots, cases, vm, run) -> dict:
    """The kernel's own log beside the console: which loader started it, with which archive, in which start."""
    log = cases.ask(vm, "sudo dmesg --time-format raw 2>/dev/null || sudo dmesg")
    lines = [line for line in log.splitlines() if re.search(r"Linux version|Command line:|Run \S+ as init process", line)]
    options = cases.ask(vm, "cat /proc/cmdline").split()
    marks = re.findall(r"live-root ([0-9a-f]{8})\.\d+ \w+: ", vm.text())
    built = parse_json((cases.args.iso.parent / "build-receipt.json").read_bytes())
    return {"kernelLog": [re.sub(r"\s+", " ", line)[:200] for line in lines],
            "firstProgramAfterTheKernel": [name for line in lines for name in ("Linux version", "Run /init as init process") if name in line][:2]
            == ["Linux version", "Run /init as init process"],
            "image": next((word.removeprefix("ferox.image=") for word in options if word.startswith("ferox.image=")), None) == manifest(boots.iso, built)["image"],
            "sameStart": bool(marks) and set(marks) == {run["bootId"][:8]},
            "loaderWords": [word for word in options if word.lower().startswith(("boot_image=", "initrd="))]}


def running_root(cases, vm) -> dict:
    """What runs, compared with the ISO and its build receipt."""
    receipt = parse_json((cases.args.iso.parent / "build-receipt.json").read_bytes())
    package = pacman(cases, vm, "-Qqo /usr/lib/modules/$(uname -r)/pkgbase")
    running = {"kernel": pacman(cases, vm, f"-Q {package}").removeprefix("linux "),
               "image": cases.ask(vm, "sed -n 's/.*ferox.image=\\([0-9a-f]*\\).*/\\1/p' /proc/cmdline"),
               "root": cases.ask(vm, f"sha512sum {BASE}", 180).split()[0]}
    medium = cases.ask(vm, "findmnt -no SOURCE,FSTYPE,OPTIONS /run/archiso/bootmnt").split()
    return {"receiptIsOfThisISO": receipt["image"]["sha256"] == cases.iso_sha256, "running": running, "medium": medium[0],
            "differences": [str(item) for item in candidate.check_running(manifest(cases.args.iso, receipt), running)],
            "readOnly": medium[1] == "iso9660" and "ro" in medium[2].split(",")
            and cases.ask(vm, "findmnt -no FSTYPE,OPTIONS /run/archiso/airootfs").startswith("squashfs ro")}


def replaced(iso: Path, old: bytes, new: bytes) -> int:
    """Change every place of a file that has these bytes, and say how many there were."""
    assert len(old) == len(new)
    count, place = 0, 0
    with iso.open("r+b") as stream, mmap.mmap(stream.fileno(), 0) as data:
        while (place := data.find(old, place)) >= 0:
            data[place:place + len(old)] = new
            count += 1
    return count


def without_bios_entry(iso: Path) -> str:
    """Empty the first entry of the boot catalog. The section for UEFI and every file stay."""
    with iso.open("r+b") as stream:
        def read(number: int, count: int = 1) -> bytes:
            stream.seek(number * SECTOR)
            return stream.read(count * SECTOR)
        stream.seek(iso_layout.descriptors(read, iso.name)[1] * SECTOR + 32)
        stream.write(bytes(32))
    return "the boot catalog has no entry for BIOS"


def without_loader(iso: Path) -> str:
    """Take the fallback loader out of its directory in the EFI partition, as if nobody had copied it there."""
    part = next(item for item in boot_path.Medium.open(iso).partitions if item["efiSystem"])
    start, count = part["start"], 0
    with iso.open("r+b") as stream, mmap.mmap(stream.fileno(), 0) as data:
        place, end = start, start + part["bytes"]
        while 0 <= (place := data.find(FALLBACK, place, end)):
            if (place - start) % 32 == 0 and not data[place + 11] & 0x08:  # a directory entry of a file, and no text
                entry = place
                while entry >= start and (entry == place or data[entry + 11] == 0x0F):  # and the parts of its long name before it
                    data[entry] = 0xE5
                    entry -= 32
                count += 1
            place += 1
    if not count:
        raise OSError("the EFI partition has no fallback loader to take away")
    return "the EFI partition has no BOOTX64.EFI"


def without_archive(firmware):
    def change(iso: Path) -> str:
        word = INITRD[firmware]
        if not replaced(iso, word, b"#" + word[1:]):
            raise OSError("no entry names the initial archive")
        return "the boot entry names no initial archive"
    return change


def broken_start(boots, name, change):
    """Start a changed copy with a fresh store, and follow it to its end."""
    cases = boots.cases
    copy = cases.args.out / f"{name}.iso"
    shutil.copyfile(boots.iso, copy)
    try:
        words = change(copy)
        with boots.start(name, iso=copy) as vm:
            boots.route(vm)
            end = 240 * cases.slow
            while vm.elapsed() < end and "No bootable device." not in vm.firmware_log():
                if re.search(r"Kernel panic - not syncing[^\n]*|BdsDxe: No bootable option[^\n]*|live-root \S+ STOP at [^\n]*|\[live@ferox ", vm.text()):
                    break
                vm.settle(quiet=30, limit=1)
            vm.settle(quiet=2, limit=10)
            if "No bootable device." in vm.firmware_log():
                vm.note(f"{attempts.FIRMWARE}No bootable device.")
        log = (cases.args.out / name / "firmware-debug.log").read_text(errors="replace")
        return words, {**ended(boots.runs[name]), "entryShown": shown_at(boots.runs[name], boots.entry) is not None,
                       "firmwareLog": [line.strip() for line in log.splitlines() if re.search(r"Boot(?:ing from| failed)|No bootable", line)][:4],
                       "copy": sha256(copy) != cases.iso_sha256, "isoUnchanged": sha256(boots.iso) == cases.iso_sha256}
    finally:
        copy.unlink(missing_ok=True)
        boots.forget(name)


def selected_entry(boots, vm, run) -> dict:
    """The option that the UEFI firmware started, and the loader's own word for its file."""
    current = boots.variable(vm, "BootCurrent", GLOBAL)
    number = f"Boot{int.from_bytes(current, 'little'):04X}" if current else None
    option = number and boots.variable(vm, number, GLOBAL)
    name = re.search(r'BdsDxe: starting (Boot[0-9A-F]{4}) "([^"]*)"', vm.text())
    return {"started": name and name[1], "name": name and name[2].strip(), "current": number, "loader": boots.text(vm, "LoaderInfo"),
            "file": boots.text(vm, "LoaderImageIdentifier").upper(), "selected": boots.text(vm, "LoaderEntrySelected"),
            # An option that somebody saved for this medium would name a file on it.
            "optionNamesAFile": option is not None and ".\0E\0F\0I\0".encode() in option.upper()}


def ordinary(boots):
    """The two cold starts, and every case that needs only them."""
    cases, firmware = boots.cases, boots.name
    bios = firmware == "bios"
    # An unrelated volume beside the ISO in the second start. A disk with a home on it is something that a system could want.
    disk = cases.args.out / "unrelated.img"
    before = make_home_disk(disk)
    state = cases.args.out / "guest.state"
    with boots.start("first") as vm:
        first = boots.enter("first", vm)
        entry = {} if bios else selected_entry(boots, vm, first)
        seen, root = handoff(boots, cases, vm, first), running_root(cases, vm)
        vm.send("\r")
        shell = cases.shell_identity(vm)[1]
        if not bios:
            flags = {name: boots.variable(vm, name, GLOBAL) for name in ("SecureBoot", "SetupMode")}
            files = dict(vm.identity["firmwareFiles"])
        vm.settle()
        save(vm, state, 300 * cases.slow)
    # The variable store goes with the saved guest, as a person would keep it.
    try:
        with boots.start("resumed", machine=lambda **options: Resumed(state, **options), store=first.get("store")) as vm:
            vm.send("\r")
            boots.runs["resumed"] |= {"answer": cases.shell_identity(vm)[0].expected, "bootId": cases.ask(vm, "cat /proc/sys/kernel/random/boot_id"),
                                      "machineId": cases.ask(vm, "cat /etc/machine-id")}
    finally:
        state.unlink(missing_ok=True)
    with boots.start("second", disks=(disk,)) as vm:
        second = boots.enter("second", vm)
        beside = {**running_root(cases, vm), "diskSeen": cases.ask(vm, "lsblk -dno LABEL /dev/vda"), "diskMounted": cases.ask(vm, "lsblk -no MOUNTPOINTS /dev/vda"),
                  "started": None if bios else selected_entry(boots, vm, second)["name"], "route": ROUTE["optical"] in vm.firmware_log() if bios else None}
    beside["diskUnchanged"] = sha256(disk) == before
    disk.unlink()
    shutil.rmtree(disk.with_suffix(".d"))
    now = {"isoUnchanged": sha256(boots.iso) == cases.iso_sha256}

    stages = times(first)
    checkpoints = {"firmware-route": stages.get("firmware-route"), "loader's entry": shown_at(first, boots.entry), "early-userspace": stages.get("early-userspace"),
                   "live-medium": stages.get("live-medium"), "root-transfer": stages.get("root-transfer"), "target-init": stages.get("target-init"), "answer": stages.get("answer")}
    limits = boots.limits
    attached = [row["file"] for row in cases.identity["attached"] if row["file"] == boots.iso.name]
    route = {"firmwareSaid": ROUTE["optical"] if bios else entry["name"], "entryShown": boots.entry, "entryAt": checkpoints["loader's entry"], "attached": attached}
    if bios:
        cases.case("OSB-265/cold-start", "Start a cold BIOS machine with the ISO as its disc.", expected="The loader shows the entry of this very medium after the firmware chose the disc.",
                   require={"ordered": True, "attached": [boots.iso.name], "image": True, **now}, limits=limits,
                   observed={**route, "ordered": cold_start.in_order([checkpoints["firmware-route"], checkpoints["loader's entry"]]), "image": seen["image"], "checkpoints": checkpoints, **now})
    else:
        cases.case("OSB-271/fresh-store", "Give the machine the reviewed firmware code and a copy of the empty variable store, and look at each file by itself.",
                   expected="Two identities, a store that equals the template before the start, and a template that nobody changed.",
                   require={"storeIsFresh": [], "codeIsNotTheStore": True, "templateUnchanged": True, "codeUnchanged": True, "registered": ["ovmf", "ovmf-variables"]}, limits=limits,
                   observed={"storeIsFresh": [item.code for item in cold_start.fresh_store(**first["variables"])], "codeIsNotTheStore": boots.stores["code"] != boots.stores["template"],
                             "identities": boots.stores, "templateUnchanged": sha256(boots.template) == boots.stores["template"], "codeUnchanged": sha256(boots.code) == boots.stores["code"],
                             "registered": sorted(filter(None, cold_start.uefi_scope(files, None, None)["firmware"].values()))})
        used = sha256(first["store"])
        cases.case("OSB-271/used-store", "Offer the store that the first start has written to.", expected="It is refused as evidence that a firmware finds the medium by itself.",
                   require={"refused": ["used-variables"], "changed": True}, limits=(*limits, *MADE_UP),
                   observed={"refused": [item.code for item in cold_start.fresh_store(used, boots.stores["template"])], "changed": used != boots.stores["template"]})
        cases.case("OSB-272/discovery", "Start the ISO with a store that has no entry for it.", expected="The firmware makes an option for the drive itself and finds the fallback loader, whose menu has this medium's entry.",
                   require={"storeIsFresh": [], "option": True, "optionNamesAFile": False, "file": "\\EFI\\BOOT\\BOOTX64.EFI", "loader": True, "ordered": True, "attached": [boots.iso.name], **now}, limits=limits,
                   observed={**route, **entry, "option": entry["started"] is not None and entry["started"] == entry["current"], "loader": entry["loader"].startswith("systemd-boot "), "loaderVersion": entry["loader"],
                             "storeIsFresh": [item.code for item in cold_start.fresh_store(**first["variables"])],
                             "ordered": cold_start.in_order([checkpoints["firmware-route"], checkpoints["loader's entry"]]), **now})
    cases.case(f"OSB-{266 if bios else 273}/ordered", "Put the console's checkpoints of that start beside the kernel's own log.",
               expected="Firmware, loader, kernel, initial archive and root in this order, all of one start and one image.",
               require={"ordered": True, "firstProgramAfterTheKernel": True, "image": True, "sameStart": True, "lastConfirmed": "answer"}, limits=limits,
               observed={**seen, "ordered": cold_start.in_order(list(checkpoints.values())), "checkpoints": checkpoints, "lastConfirmed": first["classification"]["lastConfirmed"]})
    cases.case(f"OSB-{267 if bios else 274}/running-root", "Ask the running system for its kernel, its image and its packed root.", expected="They are those of the ISO and its build receipt.",
               require={"receiptIsOfThisISO": True, "differences": [], "medium": "/dev/sr0", "readOnly": True}, observed=root, limits=limits)
    cases.case(f"OSB-{267 if bios else 274}/unrelated-disk", "Attach a disk with somebody's home on it, and start again.", expected="The same root from the same disc, and a disk that nobody mounted or changed.",
               require={"differences": [], "medium": "/dev/sr0", "readOnly": True, "diskSeen": "home", "diskMounted": "", "diskUnchanged": True,
                        **({"route": True} if bios else {"started": entry["name"]})}, observed=beside, limits=limits)
    shell_ticket = 268 if bios else 275
    index = trace_view.look(first["trace"])[0]
    cases.case(f"OSB-{shell_ticket}/fresh-answer", "Ask the shell on the serial console a fresh question.", expected="The computed answer, from the final root of this start.",
               require={"liveSystem": True, "eligible": True, "ownSession": True, "answered": True}, limits=limits,
               observed={**shell, "eligible": index["eligible"], "ownSession": index["capture"]["session"] == first["session"], "answered": ended(first)["answered"], "transcriptSha256": index["capture"]["sha256"]})
    last = "login: live (automatic login)" if bios else "BdsDxe: starting "
    cut = cold_start.until(first["trace"], last)
    short, found = trace_view.look(cut)[0], attempts.classify(cut)
    if bios:
        cases.case("OSB-268/banner-only", "Cut the same transcript off after the login's own line.", expected="It is incomplete, and no interaction is claimed.",
                   require={"eligible": False, "outcome": "incomplete", "said": True, "guest": "unverified", "lastConfirmed": "target-init"}, limits=(*limits, *MADE_UP),
                   observed={"eligible": short["eligible"], "outcome": short["outcome"], "problems": short["problems"], "said": "no shell answered a question of this capture" in short["problems"],
                             "guest": found["outcome"], "lastConfirmed": found["lastConfirmed"]})
    else:
        cases.case("OSB-275/firmware-only", "Cut the same transcript off after the firmware's own line.", expected="The login stays unresolved.",
                   require={"eligible": False, "outcome": "incomplete", "said": True, "guest": "unverified", "lastConfirmed": "firmware-route"}, limits=(*limits, *MADE_UP),
                   observed={"eligible": short["eligible"], "outcome": short["outcome"], "problems": short["problems"], "said": "no shell answered a question of this capture" in short["problems"],
                             "guest": found["outcome"], "lastConfirmed": found["lastConfirmed"]})
    again = 269 if bios else 276
    resumed = boots.runs["resumed"]
    refused = cold_start.independent(first, resumed)
    cases.case(f"OSB-{again}/second-cold-start", "Start the same ISO again in a new machine" + ("." if bios else " with a second fresh variable store."),
               expected="Another start, with nothing of the first, and an equally usable shell.",
               require={"problems": [], "outcomes": ["usable-shell"] * 2, **now}, limits=(*limits, "The IDs were compared and are not recorded."),
               observed={"problems": [str(item) for item in cold_start.independent(first, second)], "outcomes": [run["classification"]["outcome"] for run in (first, second)],
                         "seconds": [times(run).get("answer") for run in (first, second)], **now})
    codes = sorted({item.code for item in refused})
    cases.case(f"OSB-{again}/resumed", "Save the memory of the first guest, let another machine take it over, and offer its shell as a second start.",
               expected="The shell answers, and still it is no cold start.",
               require={"answered": True, "refused": True, "sameState": ["/bootId", "/machineId"], "firmwareSeen": False}, limits=(*limits, "The guest was resumed for this contrast only."),
               observed={"answered": bool(resumed["answer"]), "refused": {"resumed-guest", "no-cold-start", "same-state"} <= set(codes), "codes": codes,
                         "sameState": sorted(item.path for item in refused if item.code == "same-state"), "firmwareSeen": "firmware-route" in times(resumed)})
    if not bios:
        scope = cold_start.uefi_scope(files, *(flags[name] and flags[name][0] for name in ("SecureBoot", "SetupMode")))
        receipt = next(item for item in cases.receipts if item["criterionId"] == "OSB-275/fresh-answer")
        kept = json.dumps(receipt, sort_keys=True)
        cases.case("OSB-278/ordinary-scope", "Read the policy, the firmware's files and the guest's own SecureBoot variable of the first start.",
                   expected="An ordinary UEFI start and nothing more.",
                   require={"policy": "included", "secureBootRow": "excluded", "secureBoot": "off", "verified": ["ordinary UEFI start"], "plainClaim": []}, limits=limits,
                   observed={**scope, "plainClaim": [item.code for item in cold_start.claim(scope, receipt, "ordinary UEFI start")]})
        words = "a signed chain from the firmware to the shell"
        cases.case("OSB-278/signed-chain", f"Call the receipt of the shell '{words}'.", expected="The claim is refused, and the receipt stays as it is.",
                   require={"refused": ["unsupported-claim"], "receiptUnchanged": True, "receiptVerdict": "Pass"}, limits=(*limits, *MADE_UP),
                   observed={"refused": [item.code for item in cold_start.claim(scope, receipt, words)], "message": [str(item) for item in cold_start.claim(scope, receipt, words)],
                             "receiptUnchanged": json.dumps(receipt, sort_keys=True) == kept, "receiptVerdict": receipt["observation"]["verdict"]})
    boots.forget("first", "second")


def removable(boots):
    """The same bytes as a USB drive, which each firmware reaches by another way than a disc."""
    cases, bios = boots.cases, boots.name == "bios"
    ticket = 270 if bios else 277
    optical = [receipt for receipt in cases.receipts if receipt["target"]["id"].endswith("-optical")]
    with boots.start("usb", usb=True) as vm:
        run = boots.enter("usb", vm)
        root = running_root(cases, vm)
        entry = {} if bios else selected_entry(boots, vm, run)
        way = {"transport": cases.ask(vm, "lsblk -dno TRAN /dev/sda"), "opticalDrive": cases.ask(vm, "ls /dev/sr0 2>/dev/null"),
               "firmwareSaid": ROUTE["usb"] if bios and ROUTE["usb"] in vm.firmware_log() else entry.get("name")}
    cold = [str(item) for item in cold_start.cold(run)]
    cases.case(f"OSB-{ticket}/usb-drive", "Attach the ISO as a USB drive and as nothing else, and start it through the firmware.",
               expected="The firmware picks the drive, and the shell answers from the same root as on a disc.",
               require={"cold": [], "outcome": "usable-shell", "transport": "usb", "opticalDrive": "", "differences": [], "readOnly": True, "onTheDrive": True, "pickedTheDrive": True, "isoUnchanged": True},
               limits=(*boots.limits, "An emulated USB drive. Whether F1 needs this route is the owner's choice and still open."),
               observed={**root, **way, "cold": cold, "outcome": run["classification"]["outcome"], "onTheDrive": root["medium"].startswith("/dev/sda"),
                         "pickedTheDrive": way["firmwareSaid"] is not None and (bios or "USB" in way["firmwareSaid"].upper()), "isoUnchanged": sha256(boots.iso) == cases.iso_sha256})
    usb = [receipt for receipt in cases.receipts if receipt["target"]["id"].endswith("-usb")]
    cases.route = "optical"
    rows = [cold_start.transports(receipts, cases.iso_sha256, boots.name) for receipts in (optical, usb)]
    cases.case(f"OSB-{ticket}/optical-only", "Ask for the verdict of the USB row with nothing but the receipts of the disc, and then the other way round.",
               expected="The row without a receipt of its own stays Not run.",
               require={"withTheDisc": {"optical": True, "removable": "Not run"}, "withTheDrive": {"optical": "Not run", "removable": True}, "opticalReceipts": True}, limits=(*boots.limits, *MADE_UP),
               observed={"withTheDisc": {"optical": rows[0]["optical"]["verdict"] != "Not run", "removable": rows[0]["removable"]["verdict"]},
                         "withTheDrive": {"optical": rows[1]["optical"]["verdict"], "removable": rows[1]["removable"]["verdict"] != "Not run"},
                         "opticalReceipts": bool(optical), "receipts": rows[0]["optical"]["receipts"]})
    boots.forget("usb")


def faulty_media(boots):
    cases, bios = boots.cases, boots.name == "bios"
    words, seen = broken_start(boots, "no-entry", without_bios_entry if bios else without_loader)
    cases.case("OSB-265/no-bios-entry" if bios else "OSB-272/no-loader", f"On a copy, {words}. Start it" + ("." if bios else " with a fresh store."),
               expected="No loader checkpoint, and no shell.",
               require={"outcome": "guest-failed", "stage": "loader" if bios else "firmware-route", "entryShown": False, "answered": False, "copy": True, "isoUnchanged": True},
               observed=seen, limits=(*boots.limits, *COPY))
    words, seen = broken_start(boots, "no-archive", without_archive(boots.name))
    cases.case(f"OSB-{266 if bios else 273}/no-archive", f"On a copy, {words}. Start it.", expected="The kernel is the last stage, and no first program is claimed.",
               require={"outcome": "guest-failed", "last": "kernel", "stage": "early-userspace", "entryShown": True, "answered": False, "copy": True, "isoUnchanged": True},
               observed=seen, limits=(*boots.limits, *COPY))


def firmware_starts(cases):
    boots = Firmware(cases)
    ordinary(boots)
    removable(boots)


def broken_media(cases):
    faulty_media(Firmware(cases))


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [firmware_starts, broken_media]))
