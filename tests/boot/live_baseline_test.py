#!/usr/bin/env python3
"""Boot the unchanged ISO without a network, and judge the zero-profile baseline from what this one start shows.

It asks for no profile, no desktop, no account and no remote step, and does one local administrative read.
"""

import json
from pathlib import Path
import sys

from boot_test import repository_state
from guest_cases import main
from live_session_test import STARTED, USER_STARTED

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import zero_profile  # noqa: E402

LIMITS = ("That nothing can connect does not show that software for it is absent or switched off.",
          "Each part is a check of this start only. Whether the image reaches a prompt on this firmware is decided by the boot test.")
SITUATION = "Boot without a network card, log in on the serial console, and read root's account state with sudo."


def zero_profiles(cases):
    with cases.boot("zero-profile") as vm:
        prompt = cases.log_in(vm).prompt_at
        events = map(json.loads, (vm.out_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines())
        typed = sum(event["direction"] != "rx" and event["t"] < prompt for event in events)
        user, terminal = cases.ask(vm, 'echo "$(id -un)" "$(tty)"').split()
        seen = {
            "ferox": cases.ask(vm, "sudo find /etc /usr/lib /usr/share /var/lib -path '*ferox*' ! -type d").splitlines(),
            "defaultTarget": cases.ask(vm, "systemctl get-default"),
            "started": sorted({*cases.ask(vm, STARTED, 120).split(), *cases.ask(vm, USER_STARTED, 120).split()}),
            "login": {"user": user, "terminal": terminal, "typed": typed},
            "interfaces": [line.split()[0] for line in cases.ask(vm, "ip -br link").splitlines()],
            "listeners": [line.split()[4] for line in cases.ask(vm, "ss -H -l -t -u -n").splitlines()],
            "rootAccount": cases.ask(vm, "sudo passwd -S root").split()[:2]}
    verdicts = zero_profile.judge({"image": f"sha256:{cases.iso_sha256}", "revision": repository_state()[0],
                                   "target": f"x86-64-qemu-{cases.args.firmware}-{cases.args.accel}-optical", "seen": seen})
    for part, verdict in verdicts.items():
        cases.case(f"VER-004/{part}", SITUATION, expected="Nothing in this start speaks against this part of the baseline.",
                   require={"verdict": "Pass", "reason": None},
                   observed=verdict | {name: seen[name] for name in zero_profile.PARTS[part][0]}, limits=LIMITS)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [zero_profiles]))
