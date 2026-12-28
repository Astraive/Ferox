#!/usr/bin/env python3
"""Damage one part of a copy of the ISO at a time: read the copy first, start it, and start the unchanged ISO again after it.

The firmware starts the medium as a computer does. What the reader found before the start and how far the guest came are two
observations. The ISO itself is never changed, and each copy is deleted after its case. Further cases lose the console capture
of a healthy guest, end the first program of the live root, take acceleration away and offer other launch plans.
"""
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import re
import shutil
import sys

import attempts
from boot_test import DEAD_END
from guest_cases import main
import launch_plan
from live_root_test import Lab
import media_check
from serial_vm import CaptureLost, sha256

from ferox_image import boot_path, iso_layout
from ferox_image.documents import Refusal
from ferox_image.iso_layout import SECTOR

COPY = ("The medium was a disposable copy of the ISO with the described change.",)
CUT = 1 << 20


def sector(stream):
    def read(number: int, count: int = 1) -> bytes:
        stream.seek(number * SECTOR)
        return stream.read(count * SECTOR)
    return read


def cut_end(iso: Path) -> str:
    with iso.open("r+b") as stream:
        stream.truncate(iso.stat().st_size - CUT)
    return f"the last {CUT} bytes are gone"


def blank_catalog(iso: Path) -> str:
    with iso.open("r+b") as stream:
        place = iso_layout.descriptors(sector(stream), iso.name)[1]
        stream.seek(place * SECTOR)
        stream.write(bytes(SECTOR))
    return "the sector of the boot catalog is empty"


def drop_efi_image(iso: Path) -> str:
    """As if the writer had never been given the image: no entry, no partition and no content. The rest stays in its place."""
    medium = boot_path.Medium.open(iso)
    entry = medium.entry(media_check.planned()["uefi"])
    part = next(item for item in medium.partitions if item["efiSystem"])
    with iso.open("r+b") as stream:
        place = iso_layout.descriptors(sector(stream), iso.name)[1] * SECTOR
        stream.seek(place + 64)  # the section after the BIOS entry
        stream.write(bytes(SECTOR - 64))
        if part["table"] == "mbr":
            stream.seek(446 + 16 * (part["number"] - 1))
            stream.write(bytes(16))
        else:  # without its signature the table does not count
            stream.seek(512)
            stream.write(bytes(8))
        stream.seek(entry["sector"] * SECTOR)
        for _ in range(part["bytes"] // SECTOR):
            stream.write(bytes(SECTOR))
    return "the EFI image, its boot entry and its partition are gone"


def cut_archive(iso: Path) -> str:
    """Empty the second half of the initial archive, in every copy that a firmware can load."""
    content = next(iter(media_check.archives(iso).values()))
    half, head, places = len(content) // 2, content[:SECTOR], []
    with iso.open("r+b") as stream:
        before, start = b"", 0
        while part := stream.read(64 << 20):  # every place where the archive begins
            block = before + part
            places += [start + found.start() for found in re.finditer(re.escape(head), block)]
            before = block[-(len(head) - 1):]
            start += len(block) - len(before)
        whole = 0
        for place in places:
            stream.seek(place)
            if stream.read(len(content)) == content:  # a file of the EFI image could lie in pieces
                stream.seek(place + half)
                stream.write(bytes(len(content) - half))
                whole += 1
    if whole < len(media_check.archives(iso)):
        raise OSError(f"only {whole} copies of the initial archive lie in one piece")
    return "the second half of the initial archive is empty"


def change_root(iso: Path) -> str:
    medium, _, name = media_check.payload(iso)
    place = medium.files[name]
    with iso.open("r+b") as stream:
        stream.seek(place["start"] + place["bytes"] // 2)
        byte = stream.read(1)[0]
        stream.seek(-1, 1)
        stream.write(bytes([byte ^ 1]))
    return "one bit in the middle of the packed root is another one"


# Each fault, and the part at which the reader has to stop.
CHANGES: dict[str, tuple[Callable[[Path], str], str]] = {
    "truncated": (cut_end, "length"), "no-catalog": (blank_catalog, "bios-catalog"), "no-efi-image": (drop_efi_image, "efi-image"),
    "short-archive": (cut_archive, "initial-archive"), "changed-root": (change_root, "packed-root")}


@contextmanager
def damaged(iso: Path, directory: Path, name: str) -> Iterator[tuple[Path, str]]:
    """A copy with one change. It is gone afterwards."""
    copy = directory / f"{name}.iso"
    shutil.copyfile(iso, copy)
    try:
        yield copy, CHANGES[name][0](copy)
    finally:
        copy.unlink()


def short(found: dict) -> dict:
    """What the reader says, without the parts that are as they should be."""
    return {"stopsAt": found["stopsAt"], "damaged": {
        name: {"code": part["code"], "path": part["path"]} for name, part in found["parts"].items() if part["state"] == "damaged"},
        "intact": [name for name, part in found["parts"].items() if part["state"] == "intact"]}


def trace_of(cases, name: str, **options) -> dict:
    found = attempts.classify((cases.args.out / name / "transcript.jsonl").read_bytes(), **options)
    return {key: found[key] for key in ("outcome", "cause", "lastConfirmed", "nextUnknown")} | {
        "failure": found["failure"] and {key: found["failure"][key] for key in ("stage", "what", "text")}}


def note_route(vm) -> None:
    """SeaBIOS tells its debug port what it starts, and the console nothing."""
    said = vm.firmware_log()
    if "Booting from DVD/CD..." in said:
        vm.note("checkpoint: firmware-route")
    if "No bootable device." in said:
        vm.note(f"{attempts.FIRMWARE}No bootable device.")


def healthy(cases, name: str) -> dict:
    """Start the unchanged ISO to a shell that answers, and read its digest again."""
    with cases.boot(name) as vm:
        cases.log_in(vm)
        note_route(vm)
    return {"sha256": sha256(cases.args.iso), "outcome": trace_of(cases, name)["outcome"]}


def faults(cases):
    """The reader, the start of the copy, and the control after it."""
    original, bios = cases.iso_sha256, cases.args.firmware == "bios"
    whole = media_check.check(cases.args.iso)
    first = healthy(cases, "control")
    intact = {"accepted": whole["accepted"], "bytes": whole["medium"]["bytes"], "sha256": whole["medium"]["sha256"], **short(whole)}
    good = {"accepted": True, "stopsAt": None, "damaged": {}, "sha256": original, "control": "usable-shell"}
    route = {"bios": "bios-catalog", "uefi": "efi-image"}[cases.args.firmware]
    details = {"OSB-283/intact": "length", ("OSB-284" if bios else "OSB-285") + "/intact": route, "OSB-286/intact": "initial-archive",
               "OSB-287/intact": "packed-root"}
    for criterion, part in details.items():
        cases.case(criterion, "Read the unchanged ISO, and start it.", expected=f"The {part} is intact, and the ISO starts to a shell.",
                   require={**good, "part": "intact"}, observed={**intact, "control": first["outcome"], "part": whole["parts"][part]["state"],
                                                               "found": {key: value for key, value in whole["parts"][part].items() if key != "state"}})
    tickets = {"truncated": "OSB-283", "no-catalog": "OSB-284", "no-efi-image": "OSB-285", "short-archive": "OSB-286",
               "changed-root": "OSB-287"}
    pairs = []
    for name in ("truncated", "no-catalog" if bios else "no-efi-image", "short-archive", "changed-root"):
        with damaged(cases.args.iso, cases.args.out, name) as (copy, change):
            found, seen = media_check.check(copy), None
            if name != "truncated":  # that one is refused before any start
                with cases.boot(name, iso=copy) as vm:
                    try:
                        # SeaBIOS tells only its debug port that nothing starts.
                        end = 240 * cases.slow
                        while vm.elapsed() < end and "No bootable device." not in vm.firmware_log():
                            if re.search(rf"{DEAD_END}|live-root \S+ STOP at [^\n]*", vm.text()):
                                break
                            vm.settle(quiet=30, limit=1)
                        vm.settle(quiet=2, limit=10)
                        note_route(vm)
                    except CaptureLost:
                        pass
                seen = trace_of(cases, name)
        control = healthy(cases, f"control-after-{name}")
        last, stage = {"no-catalog": ("firmware-route", "loader"), "no-efi-image": ("launch", "firmware-route"),
                       "short-archive": ("kernel", "early-userspace"), "changed-root": ("live-medium", "live-root")}.get(name, (None, None))
        observed = {**short(found), "copy": found["medium"]["sha256"] != original, "guest": seen,
                    "guestLast": seen and seen["lastConfirmed"], "guestStage": seen and seen["failure"] and seen["failure"]["stage"], "originalUnchanged": control["sha256"] == original}
        cases.case(f"{tickets[name]}/{name}", f"On a copy, {change}. Read it" + (", and start it." if seen else ". It is not started."),
                   expected=f"Stop at the {CHANGES[name][1]} before a start, and leave the ISO as it is.",
                   require={"stopsAt": CHANGES[name][1], "copy": True, "guestLast": last, "guestStage": stage, "originalUnchanged": True}, observed=observed, limits=COPY)
        pairs.append(({"change": change, "sha256": found["medium"]["sha256"], "observed": {"reader": found["stopsAt"], "guest": seen}}, control))
    paired = attempts.ledger(original, pairs)
    cases.case("OSB-290/paired", "Start the unchanged ISO again after each damaged copy.",
               expected="Every result names the original digest and one isolated change.",
               require={"original": original, "conclusive": True, "controls": ["usable-shell"] * len(pairs)},
               observed={**paired, "controls": [row["control"]["outcome"] for row in paired["pairs"]]}, limits=COPY)
    unpaired = attempts.ledger(original, [(pairs[0][0], None)])
    cases.case("OSB-290/without-a-control", "Take the control out of one pair of this run.", expected="Mark attribution inconclusive.",
               require={"conclusive": False}, observed=unpaired, limits=("The same observations, without a further start.",))


def capture(cases):
    """Lose the console of a healthy guest, and ask the guest itself through its keyboard."""
    with cases.boot("capture-lost") as vm:
        cases.log_in(vm)
        note_route(vm)
        vm.lose_capture()
        try:
            vm.expect("this never comes", 5)
            lost = None
        except CaptureLost as error:
            lost = str(error).partition(";")[0]
        status = vm.guest_status()
        vm.type_on_keyboard("sudo systemctl poweroff\n")
        vm.wait_exit(120 * cases.slow)
        ended = vm.exit_reason
    found = trace_of(cases, "capture-lost")
    cases.case("OSB-289/capture-lost", "Interrupt only the console connection of a running system, and then shut it down from its keyboard.",
               expected="The guest goes on, and the record does not call the loss a crash.",
               require={"lost": "the capture was lost while the guest was running", "status": "running", "ended": "guest-shutdown", "failure": None,
                        "outcome": "unverified", "cause": "capture"},
               observed={"lost": lost, "status": status, "ended": ended, **found})


def after_the_handover(cases):
    """End the first program of the root, after the root was mounted and handed over."""
    with Lab(cases) as lab:
        with lab.start("init-ends", "init=/usr/bin/false", iso=lab.iso) as vm:
            vm.expect(r"Kernel panic - not syncing[^\n]*", 300 * cases.slow)
            vm.settle(quiet=2, limit=10)
        found = attempts.classify((cases.args.out / "init-ends/transcript.jsonl").read_bytes())
        with lab.start("init-goes-on", iso=lab.iso) as vm:
            cases.log_in(vm)
        good = attempts.classify((cases.args.out / "init-goes-on/transcript.jsonl").read_bytes())
    cases.route = "optical"
    direct = ("QEMU loaded the kernel and the initramfs itself, so no firmware route or loader was observed.",)

    def seen(classified):
        states = {row["stage"]: row["state"] != "not reached" and row["state"] != "unknown" for row in classified["stages"]}
        return {"reached": [name for name, reached in states.items() if reached],
                "failure": classified["failure"] and {key: classified["failure"][key] for key in ("stage", "what")}}
    mounted = ["live-medium", "live-root", "root-transfer"]
    for criterion, situation, classified, wanted in (
            ("OSB-288/started", "Start the live root's own first program.", good, {
                "failure": None, "last": [*mounted, "target-init", "shell-prompt", "answer"]}),
            ("OSB-288/init-ends", "Let the first program of the live root end at once.", found, {
                "failure": {"stage": "target-init", "what": "kernel-panic"}, "last": mounted})):
        result = seen(classified)
        cases.case(criterion, situation, expected="Name the stage after the mount, and not the medium.", require=wanted,
                   observed={**result, "last": result["reached"][-len(wanted["last"]):]}, limits=direct)


def lab_rules(cases):
    """What QEMU reports about a paused or running guest, and the launch plans that never reach QEMU."""
    args = cases.args
    plan = launch_plan.plan(launch_plan.Request(args.firmware, args.accel, "optical", memory=args.memory))
    with cases.boot("lab") as vm:
        first = cases.log_in(vm)
        identity, preflight = dict(vm.identity), vm.lifecycle[0]
        links = cases.ask(vm, "ls /sys/class/net")
    lifecycle = [step["step"] for step in vm.lifecycle]
    cleaned = vm.lifecycle[-1]
    machine = identity["machine"].split("-")[1]  # as in pc-i440fx-8.2 and pc-q35-8.2
    cases.case("OSB-257/approved", "Plan the machine of this row, and ask the running QEMU for its own.",
               expected="Record effective values beside the request.",
               require={"row": f"x86_64-{args.firmware}", "accelerator": args.accel, "matches": True},
               observed={"row": plan["row"], "requested": plan["requested"], "effective": plan["effective"], "machine": identity["machine"],
                         "accelerator": identity["accelerator"],
                         "matches": machine == {"pc": "i440fx", "q35": "q35"}[plan["effective"]["machine"]]})
    cases.case("OSB-258/no-card", "Read the command line, QEMU's list of devices and the guest's own list.",
               expected="No network card anywhere.", require={"planned": [], "cards": [], "links": "lo"},
               observed={"planned": preflight["network"], "cards": identity["networkCards"], "links": links})
    cases.case("OSB-259/allowed", "Read which storage the machine has and who may write to it.",
               expected="Each device has a role and a lifetime, and the ISO is read-only.",
               require={"iso": [True], "roles": ["candidate"] if args.firmware == "bios" else ["firmware", "variable store", "candidate"]},
               observed={"iso": [row["readOnly"] for row in identity["attached"] if row["file"] == args.iso.name],
                         "roles": [row["role"] for row in preflight["storage"]], "storage": preflight["storage"]})
    cases.case("OSB-263/attached", "Compare the file that QEMU opened with the ISO and its digest.",
               expected="One exact candidate, opened read-only and unchanged by the run.",
               require={"sha256": cases.iso_sha256, "attached": [args.iso.name]},
               observed={"sha256": sha256(args.iso), "attached": [row["file"] for row in identity["attached"] if row["readOnly"]
                                                                  and not row["file"].startswith("OVMF")]})
    cases.case("OSB-264/whole-life", "Start the guest, talk to it and end the machine.",
               expected="A record of each step, and nothing disposable left.",
               require={"steps": ["preflight", "launch", "interaction", "shutdown", "cleanup"], "left": [], "machineGone": True},
               observed={"steps": lifecycle, "left": cleaned["left"], "machineGone": cleaned["machineGone"]})
    with cases.boot("software", accel="tcg", smp=1) as vm:
        software = dict(vm.identity)
    cases.case("OSB-260/reported", "Start the same machine with and without acceleration, and ask QEMU which one runs.",
               expected="The mode that QEMU reports, and never an accelerated result for the software mode.",
               require={"reported": args.accel, "software": "tcg", "softwareKvm": False},
               observed={"reported": identity["accelerator"], "software": software["accelerator"], "softwareKvm": software["queryKvm"]["enabled"]})
    with cases.boot("challenge") as vm:
        second = cases.log_in(vm)
    replayed = [name for name, answer in (("first", first), ("second", second))
                if answer.expected in (args.out / ("challenge" if name == "first" else "lab") / "serial.log").read_text()]
    cases.case("OSB-262/two-starts", "Ask the shell of two starts, and look for each answer in the other's console.",
               expected="Each answer belongs to one start.", require={"different": True, "replayed": []},
               observed={"different": first.nonce != second.nonce, "replayed": replayed})
    refused = {}
    for name, action in {
            "machine": lambda: launch_plan.plan(launch_plan.Request(args.firmware, args.accel, "optical", machine="microvm")),
            "adapter": lambda: launch_plan.inspect([*command(args, cases), "-device", "virtio-net-pci,netdev=n0", "-netdev", "user,id=n0"]),
            "second disk": lambda: launch_plan.inspect([*command(args, cases), "-drive", "if=none,id=extra,format=raw,file=/tmp/extra.img"])}.items():
        try:
            action()
            refused[name] = []
        except Refusal as refusal:
            refused[name] = [item.code for item in refusal.diagnostics]
    cases.case("OSB-257/refused-plans", "Offer another machine, a network card and a disk without a role to the launch plan.",
               expected="Each is refused, and QEMU is not started.",
               require={"machine": ["unapproved-machine"], "adapter": ["network-attached"] * 2, "second disk": ["unknown-device"]},
               observed=refused, limits=("No guest was started for these plans.",))


def command(args, cases) -> list[str]:
    """What the machine of this run was started with."""
    return json.loads((args.out / "lab/qemu-command.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [lab_rules, faults, capture, after_the_handover]))
