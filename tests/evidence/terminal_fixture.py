"""The image's own boot files with a made-up login, for the cases about consoles."""
from pathlib import Path

import evidence  # noqa: F401  (puts the image tools on the path)
import live_fixture as live
from ferox_image import live_terminal

POLICY = "image/live-terminal.json"
PROFILE = ("image/profile/syslinux", "image/profile/efiboot")
INPUTS = (POLICY, *PROFILE, *live.INPUTS)
LOGIN = "etc/systemd/system/getty.target.wants/serial-getty@ttyS0.service"


def policy(work: Path) -> live_terminal.Policy:
    return live_terminal.decode((work / "live-terminal.json").read_bytes())


def serial_login(files, links, terminal="ttyS0", speed="115200"):
    files[f"{live.SYSTEM}/serial-getty@.service"] = (
        f"[Service]\nExecStart=-/usr/bin/agetty --keep-baud {speed},57600 - ${{TERM}}\n")
    links[LOGIN.replace("ttyS0", terminal)] = "/usr/lib/systemd/system/serial-getty@.service"


def problems(work: Path, edit, capture: str | None = None) -> list[dict]:
    stage = live_terminal.capture_stage(capture) if capture else None
    with live.session(work, edit) as (_, units):
        return live.found(live_terminal.check_consoles(policy(work), work, units, stage))
