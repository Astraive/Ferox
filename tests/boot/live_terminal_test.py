#!/usr/bin/env python3
"""Check the live system's text terminal: shell, commands, language, line editing and the consoles it answers on.

The screen console is driven with the machine's own keyboard. Its answers are read from the console's memory
(/dev/vcs1), by way of the serial login or, on a machine without a serial port, of a small disk.
"""

from pathlib import Path
import re
import secrets
import sys
import time

from guest_cases import main
from serial_vm import CONSOLE, LIVE_PROMPT, SerialTimeout

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import live_terminal  # noqa: E402

POLICY = live_terminal.decode((ROOT / "image/live-terminal.json").read_bytes())
SAMPLE = "Grüße, naïve café, 5 €: „ok“ ✓"
PROOF_BYTES = 1024 ** 2


def question():
    """A command for a shell, and an answer that its echo does not contain."""
    nonce, a, b = secrets.token_hex(6), secrets.randbelow(90) + 10, secrets.randbelow(90) + 10
    return f"echo ferox-{nonce}:$(({a} * {b})):$(tty)", f"ferox-{nonce}:{a * b}:/dev/"


def shell(cases, vm):
    trace = cases.ask(vm, "env -i HOME=$HOME TERM=$TERM PS4='+$BASH_SOURCE+' bash -lixc : 2>&1 "
                          "| sed -n 's/^+*\\(\\/[^+]*\\)+.*/\\1/p' | sort -u")
    read = [path for path in trace.splitlines()]
    cases.case("OSB-184/shell-startup", "Start a login shell with an empty environment and trace the files that it reads.",
               expected="Initialization uses only declared local files.",
               require={"undeclared": [], "shell": "/bin/bash"},
               observed={"undeclared": sorted(set(read) - POLICY.startup.keys()), "read": read,
                         "shell": cases.ask(vm, "getent passwd live | cut -d: -f7"),
                         "libraries": re.findall(r"(/usr/lib/\S+)", cases.ask(vm, "ldd /usr/bin/bash"))})
    names = " ".join(POLICY.commands)
    table = dict(line.split() for line in cases.ask(
        vm, f"env -i bash -lc 'for c in {names}; do echo $c $(type -P $c || echo none); done'").splitlines())
    places = tuple(f"{directory}/" for directory in POLICY.search_path)
    cases.case("OSB-185/essential-commands", "Look up each essential command in a login shell with an empty environment.",
               expected="Required utilities resolve inside approved guest locations.",
               require={"elsewhere": []},
               observed={"elsewhere": [name for name in POLICY.commands if not table.get(name, "").startswith(places)],
                         "table": table})


def offline_defaults(cases, vm):
    who = cases.ask(vm, "id -u")
    files = cases.ask(vm, "mkdir ~/work && cd ~/work && echo b >one && echo a >>one && cp one two && mv two three "
                          "&& sort three | tr '\\n' ' ' && ls -1 && rm one three && cd && rmdir work && echo done")
    clock = cases.ask(vm, "timedatectl")
    cases.case("SYS-011/offline-defaults", "Use help and ordinary file commands as the live user, without a network.",
               expected="Usable shell behavior does not demand online time or account configuration.",
               require={"user": "1000", "files": "a b one\nthree\ndone", "help": True, "manual": True,
                        "synchronized": "no", "timeZone": "UTC"},
               observed={"user": who, "files": files, "help": "Usage: ls" in cases.ask(vm, "ls --help | head -n1"),
                         "manual": "list directory contents" in cases.ask(vm, "man ls | head -n8"),
                         "synchronized": re.search(r"System clock synchronized: (\w+)", clock)[1],
                         "timeZone": re.search(r"Time zone: (\w+)", clock)[1],
                         "clock": cases.ask(vm, "date +%Y")})


def language(cases, vm):
    cases.case("OSB-186/approved-locale", "Print text with accents, a euro sign and quotes, and one error message.",
               expected="Representative prompts and diagnostics are legible.",
               require={"text": SAMPLE, "charset": "UTF-8", "language": "C.UTF-8",
                        "diagnostic": "ls: cannot access '/nö': No such file or directory"},
               observed={"text": cases.ask(vm, f"echo '{SAMPLE}'"), "charset": cases.ask(vm, "locale charmap"),
                         "language": cases.ask(vm, "echo $LANG"), "diagnostic": cases.ask(vm, "ls /nö")})
    vm.settle()
    vm.send("LANG=xx_XX.UTF-8 bash -l\r")
    command, answer = question()
    vm.expect(LIVE_PROMPT, 30 * cases.slow)
    observed = {"explanation": cases.ask(vm, "locale 2>&1 >/dev/null | head -n1"),
                "answer": cases.ask(vm, command).startswith(answer),
                "text": cases.ask(vm, f"echo '{SAMPLE}'"), "language": cases.ask(vm, "echo $LANG"),
                "diagnostic": cases.ask(vm, "ls /none")}
    vm.send("exit\r")
    vm.expect(LIVE_PROMPT, 30 * cases.slow)
    cases.case("OSB-186/unavailable-locale", "Ask for the language xx_XX.UTF-8, which the image does not have.",
               expected="The documented fallback keeps the prompt usable without fetching data.",
               require={"explanation": "locale: Cannot set LC_CTYPE to default locale: No such file or directory",
                        "answer": True, "text": SAMPLE, "language": "xx_XX.UTF-8",
                        "diagnostic": "ls: cannot access '/none': No such file or directory"}, observed=observed)


def type_with_correction(cases, vm):
    """Type a wrong word, take part of it back, finish the line, and return what the command received."""
    nonce = secrets.token_hex(4)
    vm.settle()
    vm.send(f"printf '<%s>\\n' {nonce}-wrogn")
    vm.expect(r"-wrogn", 30 * cases.slow)
    vm.send("\x7f\x7f")
    vm.settle()
    vm.send("ng\r")
    line = vm.expect(r"^<([^>\n]*)>\n", 30 * cases.slow)[1]
    vm.expect(LIVE_PROMPT, 30 * cases.slow)
    return line == f"{nonce}-wrong"


def editing(cases, vm):
    cases.case("OSB-188/corrected-line", "Type a line, take back two letters, correct them and submit it.",
               expected="The received input matches the corrected line.",
               require={"corrected": True, "terminal": "vt220"},
               observed={"corrected": type_with_correction(cases, vm), "terminal": cases.ask(vm, "echo $TERM")})
    vm.settle()
    vm.send("TERM=ferox-unknown bash\r")
    vm.expect(LIVE_PROMPT, 30 * cases.slow)
    corrected = type_with_correction(cases, vm)
    editor = cases.ask(vm, "nano /tmp/x")
    pager = cases.ask(vm, "ls / | less | head -n1")
    vm.send("exit\r")
    vm.expect(LIVE_PROMPT, 30 * cases.slow)
    cases.case("OSB-188/unknown-terminal", "Do the same with a terminal type that the image does not know, and open an editor.",
               expected="Preserve a plain readable mode or state the unsupported endpoint.",
               require={"corrected": True, "editorSaysWhy": True, "pager": "bin"},
               observed={"corrected": corrected, "editorSaysWhy": "ferox-unknown" in editor, "editor": editor,
                         "pager": pager})


def ask_screen(cases, vm):
    """Answer a fresh question on tty1: typed on the keyboard, read from the memory of the screen."""
    command, answer = question()
    vm.type_on_keyboard(f"{command}\n")
    screen = ""
    for _ in range(20):
        screen = cases.ask(vm, "sudo cat /dev/vcs1 | tr -d '\\0' | fold -w $(sudo stty -F /dev/tty1 size | cut -d' ' -f2)")
        if answer in screen:
            break
        time.sleep(0.5)
    found = re.search(re.escape(answer) + r"(\w+)", screen)
    return found[1] if found else None


def declared_consoles(cases):
    with cases.boot("consoles") as vm:
        cases.log_in(vm)
        shell(cases, vm)
        offline_defaults(cases, vm)
        language(cases, vm)
        editing(cases, vm)

        kernel = cases.ask(vm, "cat /proc/cmdline")
        speed = cases.ask(vm, "stty speed </dev/ttyS0")
        flags = cases.ask(vm, "stty -a </dev/ttyS0")
        framing = ("n" if "-parenb" in flags else "p") + re.search(r"\bcs(\d)", flags)[1]
        active = cases.ask(vm, "cat /sys/class/tty/console/active").split()
        login = cases.ask(vm, "tty")
        primary = POLICY.primary
        cases.case("OSB-178/one-endpoint", "Follow the serial console from the kernel to the login and the capture.",
                   expected="Each resolves to the same approved terminal or recorded transition.",
                   require={"kernel": primary.device, "mainConsole": primary.device, "login": f"/dev/{primary.device}",
                            "capture": primary.device},
                   observed={"kernel": live_terminal.kernel_consoles(kernel, "kernel")[-1].device,
                             "mainConsole": active[-1], "consoles": active, "login": login,
                             "capture": live_terminal.capture_stage(CONSOLE).device})
        text = vm.text()
        # Before the kernel's first line, the firmware's terminal driver writes, not the system in the image.
        handover = re.search(r"^\[ +\d+\.\d{6}\]", text, re.MULTILINE)
        start = handover.start() if handover else len(text)
        cases.case("OSB-179/serial-framing", "Compare the speed and framing of both ends, and decode everything received "
                   "from the kernel's first line on.",
                   expected="The captured text decodes without replacement characters.",
                   require={"speed": str(primary.speed), "framing": primary.framing, "capture": CONSOLE,
                            "kernelTextSeen": True, "replacementCharacters": 0},
                   observed={"speed": speed, "framing": framing, "capture": CONSOLE, "kernelTextSeen": bool(handover),
                             "replacementCharacters": text[start:].count("\ufffd"), "characters": len(text) - start,
                             "firmwareReplacementCharacters": text[:start].count("\ufffd")},
                   limits=("QEMU passes bytes on whatever the speed is, so this shows matching settings, not a line's timing.",
                           "The boot menu is counted apart and not judged: OVMF sometimes drops the last bytes of the "
                           "menu's border, seen in 6 of 18 UEFI starts and never after the kernel's first line."))
        command, answer = question()
        serial = re.search(re.escape(answer) + r"(\w+)", cases.ask(vm, command))
        screen = ask_screen(cases, vm)
        cases.case("OSB-182/two-interactive-terminals", "Put a fresh question to each terminal, and have it name itself.",
                   expected="The response is attributable to an actual shell on that endpoint.",
                   require={"serial": primary.device, "screen": "tty1"},
                   observed={"serial": serial[1] if serial else None, "screen": screen})
        cases.case("OSB-180/both-consoles", "Give the machine both declared consoles.",
                   expected="Document the primary interactive route and secondary output.",
                   require={"decision": {"interactive": "ttyS0", "alsoInteractive": ["tty1"], "state": "primary"},
                            "mainConsole": primary.device, "screen": "tty1"},
                   observed={"decision": live_terminal.select(POLICY, kernel, active), "mainConsole": active[-1],
                             "screen": screen})
        cases.case("OSB-181/primary-present", "Start with the primary endpoint available.",
                   expected="The intended terminal handles input.",
                   require={"terminal": f"/dev/{primary.terminal}"}, observed={"terminal": login})


def screen_only(cases, vm, proof):
    """Work from the keyboard alone, and have the guest copy what tty1 shows to a disk."""
    time.sleep(45 * cases.slow)  # nothing says when the login is up, and a key press would hold the boot menu
    deadline = time.monotonic() + 240 * cases.slow
    while time.monotonic() < deadline:
        command, answer = question()
        vm.type_on_keyboard(f"clear; {command}\n")
        time.sleep(1)
        vm.type_on_keyboard("{ cat /sys/class/tty/ttyS0/type; systemctl is-active serial-getty@ttyS0; "
                            "sudo cat /dev/vcs1; } | sudo dd of=/dev/vda conv=sync,fsync\n")
        time.sleep(4)
        seen = proof.read_bytes().replace(b"\0", b"").decode("utf-8", "replace")
        found = re.search(re.escape(answer) + r"(\w+)", seen)
        if found:
            port, unit = seen.split("\n")[:2]
            # Type 0 means that no serial port answered at the place where the kernel looked for one.
            return {"screen": found[1], "present": ["tty0", *(["ttyS0"] if port != "0" else [])], "serialLogin": unit}
    return {"screen": None, "present": [], "serialLogin": "unknown"}


def proof_disk(cases, name):
    path = cases.args.out / f"{name}.img"
    path.write_bytes(bytes(PROOF_BYTES))
    return path


def no_serial_port(cases):
    disk = proof_disk(cases, "no-serial-port")
    with cases.boot("no-serial-port", disks=(disk,), serial_port=None) as vm:
        seen = screen_only(cases, vm, disk)
        cases.case("OSB-181/primary-absent", "Start a machine without a serial port.",
                   expected="Use only the documented alternative or produce an explicit blocked row.",
                   require={"screen": "tty1", "serialLogin": "inactive", "serialText": 0,
                            "decision": {"interactive": "tty1", "alsoInteractive": [], "state": "alternative"}},
                   observed={**seen, "serialText": len(vm.text()), "decision": live_terminal.select(
                       POLICY, "console=tty0 console=ttyS0,115200", seen["present"])})
    disk.unlink()


def wrong_outlet(cases):
    disk = proof_disk(cases, "wrong-outlet")
    with cases.boot("wrong-outlet", disks=(disk,), serial_port=2) as vm:
        seen = screen_only(cases, vm, disk)
        try:
            vm.challenge(LIVE_PROMPT, 30 * cases.slow)
            shell_found = True
        except SerialTimeout:
            shell_found = False
        cases.case("SYS-010/wrong-outlet", "Connect the capture to the second serial port, while the system uses the first.",
                   expected="An incompatible configuration reports the missing usable console, although the system started.",
                   require={"shellOnTheCapture": False, "systemStarted": True, "serialLogin": "active"},
                   observed={"shellOnTheCapture": shell_found, "systemStarted": seen["screen"] == "tty1", **seen},
                   limits=("The login runs on the first serial port, which is there but connected to nothing.",))
    disk.unlink()


if __name__ == "__main__":
    problems = live_terminal.check_capture(POLICY, CONSOLE)
    if problems:  # unreadable output would then say nothing about the guest
        sys.exit("\n".join(map(str, problems)))
    sys.exit(main(__doc__, __file__, [declared_consoles, no_serial_port, wrong_outlet]))
