"""The text terminal in image/live-terminal.json: its shell, commands and consoles, against a root, profile or machine."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
import os
import re

from .documents import Diagnostic, Refusal, parse_json
from .lock import Fields
from .units import Units, template

ABSOLUTE = r"(/[A-Za-z0-9._+-]+)+"
MAX_LINKS = 40


@dataclass(frozen=True)
class Endpoint:
    device: str  # the kernel's name: ttyS0, or tty0 for whichever screen console is in front
    login: str
    speed: int | None = None
    framing: str | None = None

    @property
    def terminal(self) -> str:
        """The terminal that the login unit serves."""
        return template(self.login)[1]


@dataclass(frozen=True)
class Policy:
    shell: str
    shell_needs: tuple[str, ...]
    startup: Mapping[str, str]
    search_path: tuple[str, ...]
    commands: tuple[str, ...]
    primary: Endpoint
    alternative: Endpoint

    @property
    def endpoints(self) -> tuple[Endpoint, Endpoint]:
        return self.primary, self.alternative


def decode(data: bytes) -> Policy:
    found: list[Diagnostic] = []
    top = Fields(found, parse_json(data), (), "schemaVersion shell searchPath commands consoles")
    if top.value.get("schemaVersion") != 1:
        top.wrong("unknown-version", "schemaVersion", "only version 1 is defined")
    shell = Fields(found, top.value.get("shell"), ("shell",), "program needs startup")
    startup = shell.value.get("startup")
    if not isinstance(startup, dict) or not all(isinstance(reason, str) and reason for reason in startup.values()):
        shell.wrong("missing-reason", "startup", "must be an object with what each file does")
        startup = {}
    consoles = Fields(found, top.value.get("consoles"), ("consoles",), "primary alternative")
    endpoints = {}
    for name in ("primary", "alternative"):
        fields = Fields(found, consoles.value.get(name), ("consoles", name), "device login", "speed framing")
        speed = fields.value.get("speed")
        if speed is not None and type(speed) is not int:
            fields.wrong("wrong-type", "speed", "must be a number")
        endpoints[name] = Endpoint(fields.text("device", r"tty(S?\d+)"), fields.text("login", r"[a-z-]+@tty\w+\.service"),
                                   speed, fields.optional_text("framing"))
    policy = Policy(shell.text("program", ABSOLUTE), shell.strings("needs", ABSOLUTE), startup,
                    top.strings("searchPath", ABSOLUTE), top.strings("commands"), **endpoints)
    if found:
        raise Refusal(found)
    return policy


# --- Shell and commands ---------------------------------------------------------


def locate(root: Path, path: str) -> str | None:
    """Follow a path inside the root as the guest would, links included. None means that nothing is there.

    An absolute link starts again at the root, so a file of the build machine is never found by mistake.
    """
    left, done = path.strip("/").split("/"), []
    for _ in range(MAX_LINKS + len(left) * 10):
        if not left:
            return "/" + "/".join(done) if root.joinpath(*done).exists() else None
        part = left.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            done = done[:-1]
            continue
        here = root.joinpath(*done, part)
        if here.is_symlink():
            target = str(here.readlink())
            done = [] if target.startswith("/") else done
            left = target.strip("/").split("/") + left
        elif here.exists():
            done.append(part)
        else:
            return None
    return None


def resolve_commands(root: Path, search_path: Iterable[str], commands: Iterable[str]) -> dict[str, str | None]:
    """The guest's own file for each command, by the guest's search path."""
    table = {}
    for command in commands:
        found = (locate(root, f"{directory}/{command}") for directory in search_path)
        table[command] = next((path for path in found if path and os.access(root / path[1:], os.X_OK)
                               and (root / path[1:]).is_file()), None)
    return table


def check_shell(policy: Policy, root: Path) -> list[Diagnostic]:
    """The shell has every part that it needs, and reads no start file that is not listed."""
    program = locate(root, policy.shell)
    found = [] if program and os.access(root / program[1:], os.X_OK) else [
        Diagnostic("incomplete-shell", policy.shell, "the shell itself is not there", subject=policy.shell)]
    found += [Diagnostic("incomplete-shell", path, "the shell needs this file", subject=policy.shell)
              for path in policy.shell_needs if locate(root, path) is None]
    found += [Diagnostic("missing-startup-file", path, "is listed, but not in the root", subject=path)
              for path in policy.startup if locate(root, path) is None]
    present = {f"/etc/profile.d/{path.name}" for path in (root / "etc/profile.d").glob("*.sh")}
    return found + [Diagnostic("undeclared-startup-file", path, "every login shell would read this file", subject=path)
                    for path in sorted(present - policy.startup.keys())]


def check_commands(policy: Policy, root: Path) -> list[Diagnostic]:
    return [Diagnostic("unresolved-command", ":".join(policy.search_path), "the guest has no such command",
                       subject=command)
            for command, path in resolve_commands(root, policy.search_path, policy.commands).items() if path is None]


# --- Consoles -------------------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    """What one part of the start does with a serial line or screen."""
    name: str
    device: str
    speed: int | None = None
    framing: str | None = None


def kernel_consoles(command_line: str, stage: str) -> list[Stage]:
    found = []
    for value in re.findall(r"(?:^|\s)console=(\S+)", command_line):
        device, _, options = value.partition(",")
        match = re.fullmatch(r"(\d+)([neo]\d)?.*", options)
        # The kernel takes no parity and 8 bits when a speed comes alone.
        found.append(Stage(stage, device, int(match[1]) if match else None, (match[2] or "n8") if match else None))
    return found


def boot_stages(profile: Path) -> dict[str, list[Stage]]:
    """The consoles that each boot route of the profile names, from its menu to the kernel."""
    menu = (profile / "syslinux/syslinux.cfg").read_text(encoding="utf-8")
    serial = re.search(r"^SERIAL (\d+) (\d+)$", menu, re.MULTILINE)
    entry = next((profile / "efiboot/loader/entries").glob("*.conf")).read_text(encoding="utf-8")
    return {
        "bios": ([Stage("bios menu", f"ttyS{serial[1]}", int(serial[2]), "n8")] if serial else [])
                + kernel_consoles(re.search(r"^APPEND (.*)$", menu, re.MULTILINE)[1], "bios kernel"),
        # systemd-boot has no console setting of its own: it uses the one that the firmware chose.
        "uefi": kernel_consoles(re.search(r"^options (.*)$", entry, re.MULTILINE)[1], "uefi kernel"),
    }


def login_stage(units: Units, login: str) -> Stage:
    """The terminal and the first speed that a login unit's agetty uses."""
    device = template(login)[1]
    words = " ".join(units.unit(login).values("Service", "ExecStart")).split()
    speeds = next((word for word in words if re.fullmatch(r"\d+(,\d+)*", word)), None)
    return Stage("login", device, int(speeds.split(",")[0]) if speeds else None, "n8" if speeds else None)


def check_consoles(policy: Policy, profile: Path, units: Units, capture: Stage | None = None) -> list[Diagnostic]:
    """Each stage has to use the declared primary endpoint. A mismatch names the two stages that do not connect."""
    found, primary = [], policy.primary
    started = units.started("default.target")
    logins = [login_stage(units, name) for name in started if re.fullmatch(r"(serial-)?getty@tty.+\.service", name)]
    wanted = {endpoint.terminal for endpoint in policy.endpoints}
    for login in logins:
        if login.device not in wanted:
            found.append(Diagnostic("undeclared-login", f"/{login.device}", "a login opens on a console that is not declared",
                                    subject=login.device))
    serial_login = next((login for login in logins if login.device == primary.device), None)
    for route, stages in boot_stages(profile).items():
        consoles = [stage for stage in stages if stage.name.endswith("kernel")]
        if [stage.device for stage in consoles] != [policy.alternative.device, primary.device]:
            found.append(Diagnostic("console-order", f"/{route}", "the kernel's last console is its main one, and that "
                                    "must be the declared primary", subject=primary.device,
                                    related=tuple(stage.device for stage in consoles)))
        chain = [stage for stage in stages if stage.name.endswith("menu")]
        chain += [stage for stage in consoles if stage.device == primary.device] or [Stage(f"{route} kernel", "none")]
        chain += [serial_login or Stage("login", "none")] + ([capture] if capture else [])
        for first, second in zip(chain, chain[1:]):
            if first.device != second.device:
                found.append(Diagnostic("disconnected-stages", f"/{route}",
                                        f"{first.name} uses {first.device}, but {second.name} uses {second.device}",
                                        subject=primary.device, related=(first.name, second.name)))
            elif (first.speed, first.framing) != (second.speed, second.framing):
                found.append(Diagnostic("serial-mismatch", f"/{route}",
                                        f"{first.name} uses {first.speed} {first.framing}, but {second.name} uses "
                                        f"{second.speed} {second.framing}", subject=primary.device,
                                        related=(first.name, second.name)))
    return found


def capture_stage(console: str) -> Stage:
    """The capture side's own setting, written as the kernel writes one: ttyS0,115200n8."""
    return kernel_consoles(f"console={console}", "capture")[0]


def check_capture(policy: Policy, console: str) -> list[Diagnostic]:
    """The capture has to match the declared primary before its text says anything about a guest."""
    stage, primary = capture_stage(console), policy.primary
    if (stage.device, stage.speed, stage.framing) == (primary.device, primary.speed, primary.framing):
        return []
    return [Diagnostic("serial-mismatch", "/capture", f"the capture uses {console}, but the declared console is "
                       f"{primary.device},{primary.speed}{primary.framing}", subject=primary.device,
                       related=("declared", "capture"))]


def select(policy: Policy, command_line: str, present: Iterable[str]) -> dict[str, object]:
    """Which declared endpoint takes input, given the consoles that a machine has, in any order.

    The rule follows the policy, never the order in which devices were found: the primary if it is there and
    named to the kernel, else the alternative, else nothing.
    """
    named, present = {stage.device for stage in kernel_consoles(command_line, "kernel")}, set(present)
    usable = [endpoint for endpoint in policy.endpoints if endpoint.device in named & present]
    return {"interactive": usable[0].terminal if usable else None,
            "alsoInteractive": [endpoint.terminal for endpoint in usable[1:]],
            "state": "blocked" if not usable else "primary" if usable[0] == policy.primary else "alternative"}
