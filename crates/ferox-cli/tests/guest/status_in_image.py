#!/usr/bin/env python3
"""Run feroxctl in the live system of a Ferox image, and compare its status with what the system's own tools say.

    python3 -B crates/ferox-cli/tests/guest/status_in_image.py --iso ferox.iso --firmware uefi --accel kvm --out out

The environment variable FEROXCTL names the built program. It is not part of the image: a second, read-only disk has it.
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

VOLUME, MOUNT = "FEROXCTL", "/run/feroxctl"
NOT_IN_IMAGE = "The program came from a second disk. The image does not have it."
ONLY_LIVE = "A live start. The status of an installed system was compared with a made-up directory only."


def known(fact: dict):
    """The value of a fact, or the fact itself, which then equals no value."""
    return fact["value"] if fact["state"] == "known" else fact


def ask_json(cases, vm, command: str) -> dict:
    status, said = cases.run(vm, command)
    if status:
        raise OSError(f"{command} ended with {status}: {said}")
    return json.loads(said)


def expected_status(cases, vm) -> dict:
    """The same facts, each from another program of the live system."""
    def ask(command: str) -> str:
        return cases.ask(vm, command)

    release, architecture = ask("uname -rm").split()
    file_system, source = ask("findmnt --noheadings --output FSTYPE,SOURCE /").split()
    secure_boot = None
    if cases.args.firmware == "uefi":
        # The last byte of the variable. Firmware that was built without Secure Boot has only the others.
        variables = "/sys/firmware/efi/efivars"
        secure_boot = {"0": False, "1": True, "": "unavailable"}[ask(f"od -An -tu1 -j4 {variables}/SecureBoot-* 2>/dev/null").strip()]
        if ask(f"ls {variables} | grep -c ^BootCurrent-") != "1":
            raise OSError("the firmware's variables are not mounted")
    blocks, block_bytes = map(int, ask("stat --file-system --format '%b %S' /").split())
    return {
        "kernel": {"release": release, "architecture": architecture},
        "version": ask(". /etc/os-release; echo $VERSION_ID"),
        "build": {"origin": "live", "identity": ask("grep -o 'ferox[.]image=[0-9a-f]*' /proc/cmdline | tail -n1 | cut -d= -f2")},
        "firmware": cases.args.firmware,
        "secureBoot": secure_boot,
        "storage": {"fileSystem": file_system, "source": source, "readOnly": False,
                    "sizeBytes": blocks * block_bytes},
    }


def reported_status(status: dict) -> dict:
    image, firmware, storage = (known(status[name]) for name in ("image", "firmware", "storage"))
    secure_boot = firmware.get("secureBoot")
    return {
        "kernel": known(status["kernel"]), "version": known(image["version"]), "build": known(image["build"]),
        "firmware": firmware["interface"],
        "secureBoot": secure_boot.get("value", secure_boot["state"]) if secure_boot else None,
        "storage": {name: storage[name] for name in ("fileSystem", "source", "readOnly", "sizeBytes")},
    }


def components(status: dict) -> dict:
    return {component["name"]: component["version"]["state"] for component in status["components"]}


def live(cases):
    with tempfile.TemporaryDirectory() as directory:
        tree, volume = Path(directory, "tree"), Path(directory, "feroxctl.img")
        tree.mkdir()
        shutil.copy(os.environ["FEROXCTL"], tree / "feroxctl")
        subprocess.run(["mkfs.ext4", "-q", "-L", VOLUME, "-d", tree, volume, "64M"], check=True)
        with cases.boot("feroxctl", disks=(volume,)) as vm:
            cases.log_in(vm)
            cases.ask(vm, f"sudo -n mkdir {MOUNT} && sudo -n mount -o ro /dev/disk/by-label/{VOLUME} {MOUNT}")
            command = f"{MOUNT}/feroxctl status"
            print(cases.ask(vm, command), flush=True)

            expected = expected_status(cases, vm)
            status = ask_json(cases, vm, f"{command} --json")
            cases.case("CORE-002/live-status", "Ask feroxctl as the ordinary user, and ask uname, findmnt, stat and the kernel.",
                       expected="Both say the same, and the optional parts are unavailable, as ferox-status says.",
                       require={**expected, "components": {"scud": "unavailable", "glint": "unavailable"}, "ferox-status": "2"},
                       observed={**reported_status(status), "components": components(status),
                                 "ferox-status": cases.ask(vm, "ferox-status | grep -cE '^(scud|glint) +unavailable'")},
                       limits=(NOT_IN_IMAGE, ONLY_LIVE))

            cases.ask(vm, "printf '#!/usr/bin/bash\\nsleep 600\\n' | sudo -n install -m 755 /dev/stdin /usr/local/bin/scud")
            late = ask_json(cases, vm, f"{command} --json")
            left = cases.ask(vm, "pgrep -fc '^/usr/bin/bash /usr/local/bin/scud'")
            cases.case("CORE-002/late-part", "The same with a stand-in for scud that never answers.",
                       expected="Its version is unknown, everything else is as before, and the stand-in is gone.",
                       require={**expected, "components": {"scud": "unknown", "glint": "unavailable"}, "left": "0"},
                       observed={**reported_status(late), "components": components(late), "left": left},
                       limits=(NOT_IN_IMAGE,))


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [live]))
