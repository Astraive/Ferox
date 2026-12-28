"""Which virtual machine a test may start, and which devices that machine has. Nothing is started here.

`plan` turns a request into one row of image/targets.json, or refuses it before any image is read. `inspect` reads the finished
command line of QEMU, so it sees what would be started and not what was meant. `attached` and `network_cards` read QEMU's
own answers after the start, while the guest is still paused.
"""
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import targets  # noqa: E402
from ferox_image.documents import Diagnostic, Refusal, sha256  # noqa: E402

POLICY = ROOT / "image/targets.json"
MACHINES = {"bios": "pc", "uefi": "q35"}  # the one machine on which each firmware is tested
SOURCES = ("optical", "usb", "disk")
# What may be attached: the id of the drive, its role, and what happens to it after the run.
KEPT = "stays as it is"
ROLES = {
    "cd0": ("candidate", KEPT),
    "usb0": ("second medium", KEPT),
    "later": ("medium that is plugged in later", KEPT),
    "pflash0": ("firmware", KEPT),
    "pflash1": ("variable store", "a copy, deleted with the machine"),
}
TEST_DISK = ("test disk", "belongs to the test, which deletes it")
# The devices that a test machine can have. A network card also needs a machine that may have one.
DEVICES = {"isa-debugcon", "qemu-xhci", "usb-storage", "ide-cd", "ide-hd", "ich9-ahci", "nvme", "virtio-blk-pci"}
CARDS = {"virtio-net-pci"}
# Options that would attach something without an id that can be looked up here.
UNKNOWN_STORAGE = ("-cdrom", "-hda", "-hdb", "-hdc", "-hdd", "-fda", "-fdb", "-sd", "-pflash", "-mtdblock", "-virtfs", "-fsdev")
NETWORK_CLASS = 2  # PCI class 02h: network controller


def refuse(code: str, path: str, message: str, subject: str | None = None) -> Refusal:
    return Refusal([Diagnostic(code, path, message, subject=subject)])


@dataclass(frozen=True)
class Request:
    """What a test asks for. No machine or accelerator means the one that the row has."""
    firmware: str
    accelerator: str
    source: str
    architecture: str = "x86_64"
    machine: str | None = None
    memory: int = 2048


def plan(request: Request, policy: bytes | None = None) -> dict:
    """The effective values beside the request. The accelerator stays a request until QEMU has reported one."""
    data = POLICY.read_bytes() if policy is None else policy
    decoded = targets.decode(data)
    row = targets.select(decoded, targets.Request(request.architecture, request.architecture, request.firmware))
    machine = MACHINES[row.firmware]
    if request.machine not in (None, machine):
        raise refuse("unapproved-machine", "/machine", f"{row.id} is tested on {machine}", request.machine)
    if request.source not in SOURCES:
        raise refuse("unapproved-source", "/source", f"a test starts from one of {', '.join(SOURCES)}", request.source)
    if request.accelerator not in ("kvm", "tcg"):
        raise refuse("unapproved-accelerator", "/accelerator", "a test names kvm or tcg", request.accelerator)
    return {
        "row": row.id, "policy": sha256(data), "requested": dict(vars(request)),
        "effective": {"architecture": row.architecture, "firmware": row.firmware, "loader": row.loader, "machine": machine,
                      "source": request.source, "memory": request.memory, "network": "none"},
    }


def options(text: str) -> dict[str, str]:
    """The parts of one option value. A doubled comma is a literal one, and a part without a name is the kind."""
    found = {}
    for number, part in enumerate(text.replace(",,", "\0").split(",")):
        name, equals, value = part.replace("\0", ",").partition("=")
        found[name if equals else "kind" if not number else name] = value if equals else name if not number else "on"
    return found


def values(command: Sequence[str]) -> Iterable[tuple[str, dict]]:
    """Each option of a command line with the parts of its value."""
    for word, value in zip(command, (*command[1:], "")):
        if word == "-blockdev":  # written as JSON; its last file is the one that the guest's writes reach
            node = file = json.loads(value)
            while isinstance(file.get("file"), dict):
                file = file["file"]
            yield word, {"id": node.get("node-name"), "file": file.get("filename", ""),
                         "readonly": "on" if node.get("read-only") else "off"}
        elif word.startswith("-"):
            yield word, options("" if value.startswith("-") else value)


def inspect(command: Sequence[str], disks: Iterable[str] = (), network: bool = False) -> dict:
    """The storage and the network that a command line gives the guest. Anything without a role is refused.

    `disks` has the ids of the images that the test declared as its own, so the guest may write to them.
    """
    found, storage, cards = [], [], []
    roles = {**ROLES, **{name: TEST_DISK for name in disks}}
    for word, part in values(command):
        if word in UNKNOWN_STORAGE:
            found.append(Diagnostic("unknown-device", "/storage", "has no declared role", subject=word))
        elif word in ("-nic", "-net", "-netdev") and part.get("kind") != "none":
            cards.append(f"{word} {part.get('kind')}")
        elif word == "-device" and (kind := part.get("kind", "")) in CARDS:
            cards.append(f"{word} {kind}")
        elif word == "-device" and kind not in DEVICES:  # it could be a card, or a device of this computer
            found.append(Diagnostic("unknown-device", "/devices", "is not on the list of devices", subject=kind))
        elif word in ("-drive", "-blockdev"):
            name = f"pflash{part.get('unit')}" if part.get("if") == "pflash" else part.get("id") or "without a name"
            writes = "none" if part.get("readonly") == "on" else "discarded" if part.get("snapshot") == "on" else "kept"
            if name not in roles:
                found.append(Diagnostic("unknown-device", "/storage", f"a drive without a declared role, writes {writes}",
                                        subject=name, related=(Path(part.get("file", "")).name,)))
                continue
            storage.append({"id": name, "role": roles[name][0], "file": Path(part.get("file", "")).name, "writes": writes,
                            "lifetime": roles[name][1]})
            if writes == "kept" and roles[name][1] == KEPT:
                found.append(Diagnostic("writable-original", "/storage", "the guest could change a file that has to stay as it is", subject=name,
                                        related=(Path(part.get("file", "")).name,)))
            elif writes == "kept" and (problem := unfit(Path(part.get("file", "")))):
                found.append(Diagnostic("unfit-target", "/storage", problem, subject=name, related=(Path(part.get("file", "")).name,)))
    if cards and not network:
        found += [Diagnostic("network-attached", "/network", "the guest has to be without a network", subject=card) for card in cards]
    if found:
        raise Refusal(found)
    return {"storage": storage, "network": cards, "offline": not cards}


def unfit(path: Path) -> str | None:
    """Why a guest may not write to this file. A device of the computer is never a test disk."""
    try:
        kind = os.stat(path).st_mode
    except OSError:
        return None  # QEMU will say that it is not there
    return None if stat.S_ISREG(kind) else "the guest would write to something that is no ordinary file"


def attached(blocks: Iterable[Mapping]) -> list[dict]:
    """QEMU's own list (query-block) of the media that the paused guest has."""
    return [{"device": row.get("device") or row.get("qdev", ""), "file": Path(row["inserted"]["file"]).name,
             "readOnly": row["inserted"]["ro"]} for row in blocks if row.get("inserted")]


def network_cards(buses: Iterable[Mapping]) -> list[str]:
    """QEMU's own list (query-pci) of network controllers, also behind bridges."""
    found = []
    for bus in buses:
        for device in bus.get("devices", ()):
            if device["class_info"]["class"] >> 8 == NETWORK_CLASS:
                found.append(f"{device['id']['vendor']:04x}:{device['id']['device']:04x}")
            found += network_cards([{"devices": device.get("pci_bridge", {}).get("devices", ())}])
    return found
