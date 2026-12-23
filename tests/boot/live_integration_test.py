#!/usr/bin/env python3
"""Start the live system without Scud, Glint and a network, and see who asks for them.

BRG-002 puts a stand-in for scud and glint into the root before its first program runs, in the memory layer. Each one writes
down who called it. They stay uncalled until `ferox-status` asks, also when they would answer late. A third start has a login
that asks too early and tries a connection over IPv6, and both have to be recognized. QEMU loads the kernel and the initramfs of the ISO itself there.

BRG-003 starts the unchanged ISO through the firmware, compares what is there with the input lock, and shuts it down. A second
start has a disk with a made-up package payload attached, and may not count as evidence that nothing was there.
"""

import json
from pathlib import Path
import shlex
import subprocess
import sys

from boot_test import repository_state
from guest_cases import main
from live_root_test import EARLY_PROMPT, Lab
from serial_vm import LIVE_PROMPT

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import integration  # noqa: E402
from ferox_image.lock import decode  # noqa: E402

PARTS, CALLS = ("scud", "glint"), "/srv/optional-calls"
SLOW = 60  # seconds until a late stand-in answers; ferox-status waits for 5
VOLUME = "SCUD_PAYLOAD"
NOWHERE = "/dev/tcp/2001:db8::1/80"  # an address for examples; the guest has no route to it
NO_GENERATION = {"notApplicable": "A live image has no boot generations. The identity of the image and the boot ID name the start."}
DIRECT = "QEMU loaded the kernel and the initramfs itself. No firmware or boot loader of the ISO was used."
STAND_IN = ("The calls were counted by stand-ins for both commands, in the memory layer over the unchanged packed root. A client that "
            "would look for them in another way, such as by a socket that no document names yet, is not counted. The network counter "
            "has TCP connections and UDP datagrams over IPv4 and IPv6, and no raw packets.")


def stand_in(answer: str) -> tuple[str, ...]:
    """A program that writes down who called it, and then answers."""
    return ("#!/usr/bin/bash", "read -r up _ </proc/uptime; read -r by </proc/$PPID/comm; unit=$(</proc/$$/cgroup)",
            f"echo \"${{0##*/}} $up $by ${{unit##*/}}\" >>{CALLS}", *answer.split("\n"))


def place(lab, vm, path: str, lines, mode: str = "755") -> None:
    """Write a file into the root that the initramfs has mounted, before its first program runs."""
    lab.early(vm, f"mkdir -p {Path('/sysroot' + path).parent}; printf '%s\\n' {' '.join(map(shlex.quote, lines))} "
                  f">/sysroot{path}; chmod {mode} /sysroot{path}")


def counters(cases, vm) -> dict:
    """The calls so far, each as the program and the unit that made it, and the attempts to use the network."""
    rows = [line.split() for line in cases.ask(vm, f"cat {CALLS}").splitlines()]
    return {"calls": {part: [f"{row[2]} of {row[3] if len(row) > 3 else 'no unit'}" for row in rows if row[0] == part] for part in PARTS},
            "network": integration.network_attempts(cases.ask(vm, integration.NETWORK_COMMAND))}


def active(cases, vm) -> set[str]:
    return set(cases.ask(vm, "systemctl list-units --type=service,socket --state=active --plain --no-legend | cut -d' ' -f1").split())


def identity(cases, vm) -> dict:
    return {"image": f"sha256:{cases.iso_sha256}", "revision": repository_state()[0],
            "target": f"x86-64-qemu-{cases.args.firmware}-{cases.args.accel}-{cases.route}",
            "bootId": cases.ask(vm, "cat /proc/sys/kernel/random/boot_id")}


def answers(said: str) -> dict[str, str]:
    """What ferox-status says about each optional part."""
    return {part: next((line[len(part):].strip() for line in said.splitlines() if line.startswith(f"{part} ")), "nothing")
            for part in PARTS}


def compare(cases, ticket: str, name: str, observation: dict, inventory: dict, both: dict, calls) -> None:
    value = integration.comparison(ticket, observation, NO_GENERATION, inventory, both, calls)
    (cases.args.out / f"{name}-comparison.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    print("COMPARISON " + json.dumps({"name": name, "value": value}), flush=True)


def prelogin(cases, lab, name: str, answer: str, early_client: bool = False) -> tuple[dict, dict, dict]:
    with lab.start(name, "break=postmount", iso=lab.iso) as vm:
        vm.challenge(EARLY_PROMPT, 300 * cases.slow)
        for part in PARTS:
            place(lab, vm, f"/usr/local/bin/{part}", stand_in(answer))
        place(lab, vm, CALLS, (), "666")
        if early_client:
            place(lab, vm, "/etc/systemd/system/serial-getty@.service.d/zz-early.conf",
                  ("[Service]", "ExecStartPre=-/usr/local/bin/scud --version", f"ExecStartPre=-/usr/bin/bash -c 'echo >{NOWHERE}'"), "644")
        vm.send("exit\r")
        challenge, shell = cases.shell_identity(vm)
        vm.run("sudo -n dmesg -n 1", LIVE_PROMPT, 60 * cases.slow)
        at_prompt = counters(cases, vm)
        cases.settle(vm)
        seen = {"prompt": shell["liveSystem"], "promptSeconds": round(challenge.prompt_at, 1), "atPrompt": at_prompt,
                "beforeQuery": counters(cases, vm)}
        before, began = active(cases, vm), vm.elapsed()
        said = cases.ask(vm, "ferox-status")
        seen |= {"answers": answers(said), "querySeconds": round(vm.elapsed() - began, 1), "afterQuery": counters(cases, vm),
                 "startedByQuery": sorted(active(cases, vm) - before), "said": said.splitlines()}
        observation = {**identity(cases, vm), "seen": seen}
        inventory = integration.native_inventory(cases.ask(vm, "pacman -Q 2>/dev/null"))
        vm.cut_power()
    return observation, integration.boundary(observation), inventory


def prelogin_boundary(cases):
    with Lab(cases) as lab:
        control, judged, inventory = prelogin(cases, lab, "status-control", "echo 'not set up'; exit 69")
        late, judged_late, _ = prelogin(cases, lab, "status-late", f"sleep {SLOW}; echo late")
        early, judged_early, _ = prelogin(cases, lab, "status-early", "echo 'not set up'; exit 69", early_client=True)
        nobody = {part: [] for part in PARTS}
        asked = {part: 1 for part in PARTS}

        def counted(observation: dict) -> dict:
            return {part: len(calls) for part, calls in observation["seen"]["afterQuery"]["calls"].items()}

        cases.case("BRG-002/uncalled", "Put stand-ins that count their callers into the root, log in, and then run ferox-status.",
                   expected="All counters read zero through login. The explicit query reports unavailable without starting a service.",
                   require={"verdict": "Pass", "atPrompt": {"calls": nobody, "network": 0}, "asked": asked, "startedByQuery": [],
                            "beforeQuery": {"calls": nobody, "network": 0}},
                   observed={**judged, **control["seen"], "asked": counted(control)}, limits=(DIRECT, STAND_IN))
        cases.case("BRG-002/late-answer", f"The same, and the stand-ins answer only after {SLOW} seconds.",
                   expected="The prompt does not wait for them, and the query gives up after 5 seconds each.",
                   require={"verdict": "Pass", "atPrompt": {"calls": nobody, "network": 0}, "asked": asked, "waited": False,
                            "gaveUp": True},
                   observed={**judged_late, **late["seen"], "asked": counted(late),
                             "waited": late["seen"]["promptSeconds"] > control["seen"]["promptSeconds"] + SLOW / 2,
                             "gaveUp": all("did not answer within 5 seconds" in said for said in late["seen"]["answers"].values())},
                   limits=(DIRECT, STAND_IN))
        cases.case("BRG-002/early-client", "Let the login itself ask scud, and try a TCP connection over IPv6, before it opens.",
                   expected="The counters name the early client, the failed connection is counted, and both are regressions.",
                   require={"verdict": "Fail", "named": True, "called": True, "connectionCounted": True},
                   observed={**judged_early, "atPrompt": early["seen"]["atPrompt"],
                             "named": any("serial-getty@ttyS0.service" in reason for reason in judged_early["reasons"]),
                             "called": bool(early["seen"]["atPrompt"]["calls"]["scud"]),
                             "connectionCounted": early["seen"]["atPrompt"]["network"] > control["seen"]["atPrompt"]["network"]},
                   limits=(DIRECT, STAND_IN))
        compare(cases, "BRG-002", "prelogin-client-boundary", control, inventory,
                {name: {"observation": one, "judged": verdict} for name, one, verdict in (
                    ("control", control, judged), ("negative", late, judged_late), ("earlyClient", early, judged_early))},
                {name: counted(one) for name, one in (("control", control), ("negative", late), ("earlyClient", early))})


def absence(cases, name: str, locked: dict[str, str], **options) -> tuple[dict, dict]:
    with cases.boot(name, **options) as vm:
        prompt = bool(cases.log_in(vm))
        observation = identity(cases, vm)
        volumes = [dict(item.split("=", 1) for item in shlex.split(line)) for line in cases.ask(
            vm, "lsblk --pairs --nodeps --output NAME,FSTYPE,LABEL").splitlines()]
        names = f"grep -iE '{integration.NAMES.pattern}'"  # in the guest: the whole lists would take minutes on a serial line
        size, _, altered = cases.ask(vm, "sudo pacman -Qkk nano | tail -n 1").rpartition(", ")
        found = cases.ask(vm, "sudo find / -xdev \\( -path /proc -o -path /sys \\) -prune -o "
                              "\\( -iname '*scud*' -o -iname '*glint*' -o -path '*ferox*' \\) ! -type d -print", 300)
        observation["seen"] = {
            "prompt": prompt, "medium": cases.ask(vm, "lsblk --noheadings --output PKNAME,NAME \"$(findmnt --noheadings --output SOURCE "
                                                      "/run/archiso/bootmnt)\"").split()[0],
            "mounts": cases.ask(vm, "findmnt --noheadings --list --real --output SOURCE,TARGET").splitlines(),
            # The packed root itself is a loop device of the medium.
            "volumes": [{"name": row["NAME"], "type": row["FSTYPE"], "label": row["LABEL"]} for row in volumes
                        if not row["NAME"].startswith("loop")],
            "programs": cases.ask(vm, f"compgen -c | sort -u | {names}").split(),
            "units": cases.ask(vm, "{ systemctl list-units --all --plain --no-legend; systemctl list-unit-files --no-legend; "
                                   f"systemctl --user list-unit-files --no-legend; }} | cut -d' ' -f1 | sort -u | {names}").split(),
            "files": found.splitlines(),
            "package": {"name": "nano", "version": cases.ask(vm, "pacman -Q nano 2>/dev/null").partition(" ")[2], "checked": size,
                        "altered": int(altered.split()[0])},
            "inventory": integration.native_inventory(cases.ask(vm, "pacman -Q 2>/dev/null")),
            "status": cases.ask(vm, "ferox-status").splitlines(),
            "network": integration.network_attempts(cases.ask(vm, integration.NETWORK_COMMAND)),
            "imageOfTheBootEntry": cases.ask(vm, "grep -o 'ferox.image=[0-9a-f]*' /proc/cmdline").partition("=")[2],
            "endBootId": cases.ask(vm, "cat /proc/sys/kernel/random/boot_id")}
        vm.send("sudo poweroff\r")
        vm.wait_exit(180 * cases.slow)
        observation["seen"]["end"] = vm.exit_reason
    return observation, integration.witness(observation, locked)


def bare_boot(cases):
    cases.route = "optical"  # the scenario before this one started the kernel directly
    lock = decode((ROOT / "image/inputs.lock.json").read_bytes())
    locked = {package.name: package.version for package in lock.packages if package.target == "image"}
    control, judged = absence(cases, "absence", locked)
    payload = cases.args.out / "payload"
    payload.mkdir(exist_ok=True)
    (payload / "README").write_text("A made-up payload of an optional package provider. Nothing on it works.\n")
    volume = cases.args.out / "payload.img"
    subprocess.run(["mkfs.ext4", "-q", "-L", VOLUME, "-d", payload, volume, "16M"], check=True)
    try:
        second, judged_second = absence(cases, "absence-with-payload", locked, disks=(volume,), snapshot=True)
    finally:
        volume.unlink()
    cases.case("BRG-003/absent", "Start the ISO without any other volume, look for optional parts, check one native package, and shut down.",
               expected="The package agrees with the input lock, and nothing optional is in this very start.",
               require={"verdict": "absent", "reasons": [], "boot": "reached the prompt", "programs": [], "units": [],
                        "packageOfTheLock": locked["nano"], "end": "guest-shutdown"},
               observed={**judged, **{name: value for name, value in control["seen"].items() if name != "files"},
                         "bootId": control["bootId"], "packageOfTheLock": control["seen"]["package"]["version"]},
               limits=("Names are looked for, so an optional part under another name would only show as an unlocked package or file.",
                       "Files are looked for in the root file system, and not in /run, /dev or another mount. The volumes, mounts, "
                       "programs and units are listed for themselves."))
    cases.case("BRG-003/extra-volume", f"The same with a disk that is labelled {VOLUME}.",
               expected="Not evidence of absence, by the name of the volume. The start itself is as good as before.",
               require={"verdict": "disqualified", "reasons": [f"another volume is attached: vda, ext4, label {VOLUME}"],
                        "boot": "reached the prompt", "end": "guest-shutdown"},
               observed={**judged_second, "volumes": second["seen"]["volumes"], "end": second["seen"]["end"]})
    compare(cases, "BRG-003", "bare-boot-witness", control, control["seen"]["inventory"],
            {"control": {"observation": control, "judged": judged}, "negative": {"observation": second, "judged": judged_second}},
            {"notApplicable": "Nothing was there to be called. BRG-002 counts the calls of stand-ins."})


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [prelogin_boundary, bare_boot]))
