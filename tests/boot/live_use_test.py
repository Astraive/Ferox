#!/usr/bin/env python3
"""Do the ordinary tasks of an operator at the live system's own terminal, without a network, and compare them with the image.

Every boot uses the unchanged ISO. Faults are made in the running system, in its memory layer only.
"""

from pathlib import Path
import re
import shlex
import sys

from guest_cases import main
from live_session_test import LIVE, POLICY as SESSION, WHO, commands_logged
from live_state_test import BASE
from live_terminal_test import POLICY as TERMINAL
from serial_vm import LIVE_PROMPT

from ferox_image import candidate, iso_layout  # the tests above have made them available
from ferox_image.documents import parse_json
from ferox_image.lock import decode as decode_lock

ROOT = Path(__file__).resolve().parents[2]
LOCK = {package.name: package for package in decode_lock((ROOT / "image/inputs.lock.json").read_bytes()).packages
        if package.target == "image"}
MADE_UP = "The contrast was made up on the machine that runs the test. The guest was not changed for it."
FAILING = "/usr/local/bin/ferox-failing-shell"
STARTS = "/run/ferox-shell-starts"
SERIAL = "serial-getty@ttyS0.service"
OPTIONAL = "systemd-timesyncd.service"  # installed, and off until a person asks for it
TOPICS = {  # What to look for in the usage text, to inspect something with that command.
    "ip": "addr", "journalctl": "--boot", "lsblk": "--fs", "pacman": "--query", "systemctl": "status", "timedatectl": "status"}


def pacman(cases, vm, arguments):
    """The answer of pacman. Without its warnings: at each query it says that it has no lists of the repositories."""
    return cases.ask(vm, f"pacman {arguments} 2>/dev/null")


def show(cases, vm, unit, *properties):
    """Properties of a unit, asked of the service manager."""
    text = cases.ask(vm, f"systemctl show {unit} {' '.join(f'-p {name}' for name in properties)}")
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


def manifest(iso, receipt) -> dict[str, str]:
    """What the ISO and its build receipt say about the candidate."""
    files = iso_layout.files(iso)[0]

    def read(name):
        with iso.open("rb") as stream:
            stream.seek(files[name]["start"])
            return stream.read(files[name]["bytes"]).decode()

    return {"kernel": receipt["kernel"], "root": read("/ferox/x86_64/airootfs.sha512").split()[0],
            "image": re.search(r"\bferox\.image=(\w+)", read("/loader/entries/01-ferox.conf"))[1]}


def identity(cases, vm):
    receipt = parse_json((cases.args.iso.parent / "build-receipt.json").read_bytes())
    release = cases.ask(vm, "uname -r")
    package = pacman(cases, vm, f"-Qqo /usr/lib/modules/{release}/pkgbase")
    running = {"kernel": pacman(cases, vm, f"-Q {package}").removeprefix("linux "),
               "image": cases.ask(vm, "sed -n 's/.*ferox.image=\\([0-9a-f]*\\).*/\\1/p' /proc/cmdline"),
               "root": cases.ask(vm, f"sha512sum {BASE}", 180).split()[0]}
    root = cases.ask(vm, "findmnt -no SOURCE /run/archiso/airootfs")
    backing = cases.ask(vm, f"sudo losetup -nO BACK-FILE {root}").strip()
    text = cases.ask(vm, ". /etc/os-release; echo $PRETTY_NAME")
    this = manifest(cases.args.iso, receipt)
    cases.case("OSB-291/this-candidate", "Ask the running system for its kernel, its image and its packed root, with uname, pacman, "
               "/proc/cmdline, findmnt, losetup and sha512sum.", expected="Match the running kernel and root to the candidate evidence.",
               require={"receiptIsOfThisISO": True, "kernelPackage": "linux", "backing": BASE, "differences": []},
               observed={"receiptIsOfThisISO": receipt["image"]["sha256"] == cases.iso_sha256, "kernelPackage": package, "release": release,
                         "backing": backing, "running": running, "candidate": this,
                         "differences": [str(problem) for problem in candidate.check_running(this, running)]})
    other = {**this, "image": "0" * 64, "root": "0" * 128}
    found = candidate.check_running(other, running)
    cases.case("OSB-291/another-manifest", f"Compare the same answers with the manifest of another image that also calls itself {text} and "
               "has the same kernel.", expected="Flag the incorrect association despite similar release text.",
               require={"flagged": ["image", "root"], "codes": ["other-candidate"] * 2},
               observed={"flagged": [problem.subject for problem in found], "codes": [problem.code for problem in found],
                         "releaseText": text, "messages": [str(problem) for problem in found]}, limits=(MADE_UP,))


def owner(cases, vm):
    synced = "ls -A /var/lib/pacman/sync 2>/dev/null; sudo find /var/lib/pacman /var/cache/pacman -newer /run/ferox-before"
    cases.ask(vm, "sudo touch /run/ferox-before")
    path = cases.ask(vm, "type -P bash")
    said = pacman(cases, vm, f"-Qo {path}")
    details = dict(re.findall(r"^(\S[^:]*?) *: (.*)$", pacman(cases, vm, "-Qi bash"), re.MULTILINE))
    wanted = LOCK["bash"]
    cases.case("OSB-292/shell-owner", "Ask the package records which package the live user's shell comes from.",
               expected="Resolve its exact package origin without a repository refresh.",
               require={"answer": f"{path} is owned by bash {wanted.version}", "version": wanted.version,
                        "refreshed": [], "interfaces": ["lo"]},
               observed={"answer": said, "version": details.get("Version"), "validatedBy": details.get("Validated By"),
                         "packager": details.get("Packager"), "lockedFile": f"{wanted.repository}/{wanted.filename}", "lockedDigest": wanted.digest,
                         "refreshed": cases.ask(vm, synced).split(),
                         "interfaces": [line.split()[0] for line in cases.ask(vm, "ip -br link").splitlines()]},
               limits=("The repository and the digest are those of the input lock. The installed records name the version and the "
                       "packager.",))
    cases.ask(vm, "echo mine >/tmp/ferox-unowned")
    status, output = cases.run(vm, "pacman -Qo /tmp/ferox-unowned")
    cases.case("OSB-292/unowned-file", "Ask the same about a file that the test has just made.",
               expected="Report the absent owner rather than manufacturing package attribution.",
               require={"status": 1, "answer": "error: No package owns /tmp/ferox-unowned"}, observed={"status": status, "answer": output.splitlines()[-1]})
    cases.ask(vm, "rm /tmp/ferox-unowned")


def service(cases, vm):
    facts = ("Id", "ActiveState", "SubState", "UnitFileState", "WantedBy", "RequiredBy", "Description")
    seen = {unit: show(cases, vm, unit, *facts) for unit in (SERIAL, "systemd-logind.service")}
    status = cases.ask(vm, f"systemctl status --no-pager --lines=0 {SERIAL}")
    tree = cases.ask(vm, f"systemctl list-dependencies --reverse --plain {SERIAL}").split()
    consumers = {unit: sorted({*row["WantedBy"].split(), *row["RequiredBy"].split()}) for unit, row in seen.items()}
    planned = {unit: unit in SESSION.system.starts and bool(consumers[unit]) and all(name in SESSION.system.targets for name in consumers[unit]) for unit in seen}
    cases.case("OSB-293/required-service", f"Inspect the login service {SERIAL} and systemd-logind.service with systemctl, and what wants them.",
               expected="Map observed status to the approved startup graph.",
               require={"states": {unit: "active running" for unit in seen}, 
                        "expectedConsumers": [True, True], "planned": {unit: True for unit in seen}, "statusReadable": True, "reaches": True},
               observed={"states": {unit: f"{row['ActiveState']} {row['SubState']}" for unit, row in seen.items()}, "consumers": consumers,
                         "expectedConsumers": ["getty.target" in consumers[SERIAL], "multi-user.target" in consumers["systemd-logind.service"]],
                         "planned": planned, "reasons": {unit: SESSION.system.starts.get(unit) for unit in seen},
                         "statusReadable": "Active: active (running)" in status, "reaches": "multi-user.target" in tree, "tree": tree})
    before = show(cases, vm, OPTIONAL, "ActiveState", "SubState", "UnitFileState", "ActiveEnterTimestampMonotonic", "LoadState")
    code, status = cases.run(vm, f"systemctl status --no-pager --lines=0 {OPTIONAL}")
    after = show(cases, vm, OPTIONAL, "ActiveState", "SubState", "UnitFileState", "ActiveEnterTimestampMonotonic", "LoadState")
    cases.case("OSB-293/inactive-service", f"Inspect {OPTIONAL}, which is installed and off.",
               expected="Show the different state without starting it.",
               require={"before": {"ActiveState": "inactive", "SubState": "dead", "UnitFileState": "disabled",
                                   "ActiveEnterTimestampMonotonic": "0", "LoadState": "loaded"},
                        "unchanged": True, "said": True, "status": 3},
               observed={"before": before, "after": after, "unchanged": before == after, "said": "Active: inactive (dead)" in status, "status": code})


def administration(cases, vm):
    refused, _ = cases.run(vm, "passwd -S root")
    answer = cases.ask(vm, "sudo passwd -S root").split()[:2]
    during = cases.ask(vm, "sudo id -un")
    cases.case("OSB-294/observe-and-return", "As the notice at login says, put sudo before one harmless question, about root's account.",
               expected="The operation and subsequent ordinary context are both observable.",
               require={"withoutSudo": "refused", "answer": ["root", "L"], "during": "root", "logged": 1, "after": LIVE, "notice": True},
               observed={"withoutSudo": "refused" if refused else "allowed", "answer": answer, "during": during,
                         "logged": commands_logged(cases, vm, "/passwd -S root"), "after": cases.ask(vm, WHO),
                         "notice": "Put sudo before a command" in cases.ask(vm, "cat /etc/motd.d/10-ferox-live")})


def clock(cases, vm):
    """The clock as the operator sees it."""
    cases.ask(vm, "sudo systemctl stop systemd-timedated.service")  # so that it reads the settings again
    code, text = cases.run(vm, "timedatectl status")
    facts = dict(re.findall(r"^ *([^:\n]+): (.*)$", text, re.MULTILINE))
    return {"status": code, "synchronized": facts.get("System clock synchronized"), "service": facts.get("NTP service"),
            "zone": facts.get("Time zone"), "date": cases.ask(vm, "date '+%Z %z'"),
            "readable": bool(re.fullmatch(r"\w{3} \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \w+", facts.get("Local time", ""))),
            "timesyncd": cases.ask(vm, f"systemctl is-active {OPTIONAL}"),
            "interfaces": [line.split()[0] for line in cases.ask(vm, "ip -br link").splitlines()]}


def time_state(cases, vm):
    honest = {"status": 0, "synchronized": "no", "service": "inactive", "zone": "UTC (UTC, +0000)", "date": "UTC +0000", "readable": True,
              "timesyncd": "inactive", "interfaces": ["lo"]}
    seen = clock(cases, vm)
    # The kernel's own reading. hwclock waits for a tick of the clock, which QEMU's UEFI machine does not always send.
    distance = abs(int(cases.ask(vm, "date +%s")) - int(cases.ask(vm, "cat /sys/class/rtc/rtc0/since_epoch")))
    for criterion, expected in (("OSB-187/offline", "Show the configured fallback and honest sync status."),
                                ("OSB-295/offline", "Record the actual offline status and selected fallback.")):
        cases.case(criterion, "Read the clock, the zone and the synchronization with timedatectl and date, and the computer's clock from the kernel, without a network.",
                   expected=expected, require={**honest, "followsTheComputersClock": True},
                   observed={**seen, "followsTheComputersClock": distance <= 2, "secondsApart": distance})
    link = cases.ask(vm, "readlink /etc/localtime")
    cases.ask(vm, "sudo rm /etc/localtime")
    cases.case("OSB-187/unset-zone", "Take the setting of the time zone away, /etc/localtime.",
               expected="Retain a documented safe default without claiming synchronized time.",
               require={**honest, "setting": "absent"},
               observed={**clock(cases, vm), "setting": cases.ask(vm, "test -L /etc/localtime && echo present || echo absent")})
    cases.ask(vm, f"sudo ln -s {link} /etc/localtime; sudo mount -t tmpfs none /usr/share/zoneinfo")
    missing = clock(cases, vm)
    berlin = cases.ask(vm, "TZ=Europe/Berlin date +%z")
    left = cases.ask(vm, "ls -A /usr/share/zoneinfo | wc -l")
    cases.ask(vm, "sudo umount -l /usr/share/zoneinfo")
    cases.case("OSB-295/no-zone-data", "Hide the data of all time zones, and read the same.",
               expected="Preserve readable status without fetching external data.",
               require={**honest, "zoneFiles": "0", "unknownZone": "+0000", "back": honest},
               observed={**missing, "zoneFiles": left, "unknownZone": berlin, "back": clock(cases, vm)})


def usage(cases, vm):
    """For each essential command, what `--help` says: how many lines, and whether they are a usage text."""
    table = {}
    for name in TERMINAL.commands:
        lines = cases.ask(vm, f"{name} --help 2>&1 </dev/null | head -n 400").splitlines()
        text = "\n".join(lines)
        # Most say "Usage:", systemd's tools show the command with its [OPTIONS...], and two have a form of their own.
        said = re.search(rf"^.*(\busage:|\b{name}\b.*\[OPTION).*$|^ *{name}$|^ *Commands marked with .*$", text, re.IGNORECASE | re.MULTILINE)
        table[name] = {"lines": len(lines), "usage": said is not None, "line": said and said[0].strip()[:80],
                       "topic": TOPICS.get(name) is None or TOPICS[name] in text}
    return table


def unusable(table):
    return [name for name, row in table.items() if not (row["usage"] and row["topic"])]


HIDE = "for d in man doc info; do test ! -d /usr/share/$d || sudo mount -t tmpfs none /usr/share/$d; done"
SHOW_AGAIN = "for d in man doc info; do mountpoint -q /usr/share/$d && sudo umount /usr/share/$d; done"


def local_help(cases, vm):
    # The documented way: a command's own usage text names the option, and the option answers the question.
    def query():
        usage_text = pacman(cases, vm, "--query --help")
        option = re.search(r"(-o), --owns", usage_text)
        return {"found": option and option[1], "answer": pacman(cases, vm, f"-Q {option[1] if option else ''} /usr/bin/ls")}

    answer = {"found": "-o", "answer": f"/usr/bin/ls is owned by coreutils {LOCK['coreutils'].version}"}
    table, first = usage(cases, vm), query()
    manual = cases.ask(vm, "man ls | head -n 8")
    cases.ask(vm, HIDE)
    hidden, second = usage(cases, vm), query()
    status, said = cases.run(vm, "man ls")
    cases.ask(vm, SHOW_AGAIN)
    cases.case("OSB-189/every-command", "Ask each essential command for its own usage text, with --help.",
               expected="Show how to inspect the selected operation offline.",
               require={"unusable": [], "commands": len(TERMINAL.commands), "topics": TOPICS},
               observed={"unusable": unusable(table), "commands": len(table), "matrix": table,
                         "topics": {name: topic for name, topic in TOPICS.items() if table.get(name, {}).get("topic")}})
    without = {"manual": "No manual entry for ls", "manualStatus": 16}
    said = said.splitlines()[-1] if said else ""
    cases.case("OSB-189/no-documentation", "Hide the manual pages and all other documentation, and ask each command again.",
               expected="Required usage remains discoverable without a browser.",
               require={"unusable": [], "sameTexts": True, **without},
               observed={"unusable": unusable(hidden), "sameTexts": hidden == table, "manual": said, "manualStatus": status})
    cases.case("OSB-296/built-in-help", "Find in pacman's own usage text how to ask for the owner of a file, and ask it.",
               expected="The result is understandable using local resources only.", require={**answer, "manual": True},
               observed={**first, "manual": "list directory contents" in manual})
    cases.case("OSB-296/no-manual-pages", "Do the same with the manual pages hidden.",
               expected="Keep the designated basic usage path independent of the missing bundle.", require={**answer, **without},
               observed={**second, "manual": said, "manualStatus": status})


def shell_that_fails(cases, vm):
    """Leave the shell twice: once to a good one, and once to one that ends at once. A job started before watches from outside."""
    first = cases.ask(vm, "echo $XDG_SESSION_ID $$")
    vm.settle()
    vm.send("exit\r")
    vm.challenge(LIVE_PROMPT, 60 * cases.slow)
    cases.case("OSB-183/clean-exit", "Leave the first shell with exit.", expected="The approved login path becomes available again.",
               require={"who": LIVE, "newSession": True, "service": "active"},
               observed={"who": cases.ask(vm, WHO), "newSession": cases.ask(vm, "echo $XDG_SESSION_ID $$") != first,
                         "service": cases.ask(vm, f"systemctl is-active {SERIAL}")})
    cases.ask(vm, "export SYSTEMD_COLORS=0 SYSTEMD_PAGER=")
    script = " ".join(map(shlex.quote, ("#!/usr/bin/bash", f"echo start >>{STARTS}", "exit 1")))
    cases.ask(vm, f"printf '%s\\n' {script} | sudo tee {FAILING} >/dev/null; sudo chmod 755 {FAILING}; "
                  f"sudo install -m 666 /dev/null {STARTS}; sudo usermod -s {FAILING} live")
    state = (f"echo -e \"\\\\n<watch $(wc -l <{STARTS}) $(systemctl show {SERIAL} -P ActiveState) $(systemctl show {SERIAL} -P Result) "
             "$(systemctl is-active getty@tty1.service)>\" >/dev/ttyS0")
    # It has to outlive the shell. At last it gives the live user the old shell back, and starts the login again.
    watch = (f"sleep 45; {state}; sleep 20; {state}; usermod -s /usr/bin/bash live; systemctl reset-failed {SERIAL}; "
             f"echo -e \"\\\\n<log $(journalctl -b -q -u {SERIAL} -o cat | grep -F 'repeated too quickly' | tail -n 1)>\" >/dev/ttyS0; "
             f"systemctl start {SERIAL}")
    cases.ask(vm, f"sudo systemd-run --quiet --expand-environment=no --unit=ferox-watch bash -c {shlex.quote(watch)}")
    vm.settle()
    vm.send("exit\r")
    seen = [vm.expect(r"^<watch (\d+) (\S+) (\S+) (\S+)>\n", 120 * cases.slow).groups() for _ in range(2)]
    log = vm.expect(r"^<log ([^\n]*)>\n", 60 * cases.slow)[1]
    vm.challenge(LIVE_PROMPT, 120 * cases.slow)
    starts = int(seen[0][0])
    cases.case("OSB-183/failing-shell", "Give the live user a shell that ends at once, and leave the good one. Look after 45 and 65 seconds. Then "
               "take the fault away and start the login service again.",
               expected="Record a bounded failure instead of an unobserved restart loop.",
               require={"bounded": True, "stoppedForGood": True, "state": "failed", "logged": True, "otherTerminal": "active", "afterRepair": LIVE},
               observed={"bounded": 1 <= starts <= 10, "starts": starts, "stoppedForGood": seen[0] == seen[1], "state": seen[0][1],
                         "result": seen[0][2], "otherTerminal": seen[0][3], "log": log, "logged": "repeated too quickly" in log,
                         "afterRepair": cases.ask(vm, WHO)},
               limits=("The fault was made in the running system. The ISO was not changed.",))


def boot_for(*tasks, name):
    """One start for some tasks, so that a task that ends early takes no other with it."""
    def scenario(cases):
        with cases.boot(name) as vm:
            cases.log_in(vm)
            for task in tasks:
                task(cases, vm)

    scenario.__name__ = name
    return scenario


def declined_administration(cases):
    with cases.boot("declined") as vm:
        cases.log_in(vm)
        before = commands_logged(cases, vm, "/passwd")
        vm.settle()
        vm.send("sudo passwd -S root")
        vm.expect(re.escape("sudo passwd -S root"), 30 * cases.slow)
        vm.send("\x03")
        vm.expect(LIVE_PROMPT, 30 * cases.slow)
        cases.case("OSB-294/declined", "In a fresh start, type the same command and take it back with Ctrl-C.",
                   expected="Retain an ordinary usable shell with no administrative effect.",
                   require={"after": LIVE, "loggedBefore": 0, "logged": 0, "answers": "4"},
                   observed={"after": cases.ask(vm, WHO), "loggedBefore": before, "logged": commands_logged(cases, vm, "/passwd"),
                             "answers": cases.ask(vm, "echo $((2 + 2))")})


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [
        boot_for(identity, name="identity"), boot_for(owner, service, administration, name="inspection"), declined_administration,
        boot_for(time_state, name="clock"), boot_for(local_help, name="help"), boot_for(shell_that_fails, name="failing-shell")]))
