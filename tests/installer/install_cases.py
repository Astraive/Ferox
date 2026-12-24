"""Steps that the installer's virtual machine tests share: a shell in the live system, an installation, and a start of the disk."""
from pathlib import Path
import re
import secrets
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "tests/boot"), str(HERE)]

from disk_contents import copy as copy_image  # noqa: E402
from serial_vm import ROOT_PROMPT, SerialTimeout, SerialVM  # noqa: E402

USER = "tester"
USER_PROMPT = rf"\[{USER}@ferox [^\]]*\]\$ "
GIB = 1024 ** 3
TARGET_BYTES = 12 * GIB
FINISHED = r"Ferox is installed on (/dev/\S+) \(root filesystem UUID ([0-9a-f-]{36})\)"
CHOICES = "--keymap us --locale C.UTF-8 --time-zone UTC --no-boot-entry"  # answers the questions about the choices
PROCESS = "'^bash [^ ]*/ferox-install'"  # for pgrep and pkill
UNFINISHED = "The installation did NOT finish."
# The installer's steps, and how many seconds after its line each is under way.
STAGES = {"Partitioning": 0.3, "Making filesystems": 0.3, "Copying the system": 6, "Configuring": 0.5,
          "Making it bootable": 4, "Comparing the copy with the image": 2, "Taking the first snapshot": 0, "Finishing": 0}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower())


def blank(path, size=TARGET_BYTES):
    path.unlink(missing_ok=True)
    with path.open("wb") as image:
        image.truncate(size)
    return path


class Installer:
    """A root shell in the live system of one virtual machine, with the password of the first user."""

    def __init__(self, cases, vm):
        self.cases, self.vm, self.slow = cases, vm, cases.slow
        self.password = secrets.token_hex(8)
        cases.log_in(vm)
        vm.send("sudo -i\r")
        vm.challenge(ROOT_PROMPT, 60 * self.slow)
        self.run("export SYSTEMD_COLORS=0 SYSTEMD_PAGER= HISTFILE=")
        vm.send("read -rs PASSWORD\r")
        vm.settle(quiet=1)
        vm.send(self.password + "\r", secret=True)
        vm.expect(ROOT_PROMPT, 60)

    def run(self, command, timeout=60):
        return self.vm.run(command, ROOT_PROMPT, timeout * self.slow)

    def ask(self, command, timeout=60):
        return self.run(command, timeout)[1]

    def disks(self):
        """The guest's name for each disk, by the number that the test gave it."""
        rows = [line.split() for line in self.ask("lsblk -dnro NAME,SERIAL").splitlines()]
        return {int(row[1].removeprefix("ferox-disk")): f"/dev/{row[0]}" for row in rows
                if len(row) == 2 and row[1].startswith("ferox-disk")}

    def command(self, disk, more=""):
        return f"ferox-install --disk {disk} --erase-disk {disk} --user {USER} --password-stdin {more} <<<\"$PASSWORD\""

    def install(self, disk, more="", before="", timeout=900):
        """Install, and return the exit status, the output, and what the installer left mounted."""
        status, output = self.run(f"{before} {self.command(disk, more)}", timeout)
        left = self.ask("grep -c /run/ferox-install /proc/mounts; ls -d /run/ferox-install.* 2>/dev/null")
        return {"status": status, "output": output, "left": left.splitlines()[1:] if left.startswith("0") else left}

    def power_off(self):
        self.vm.settle()
        self.vm.send("poweroff\r")
        self.vm.wait_exit(120 * self.slow)


def start(cases, disk, name, **options):
    """Start a disk without the medium. The guest's writes are thrown away, unless `snapshot` says otherwise."""
    return SerialVM(**{"disks": (disk,), "firmware": cases.args.firmware, "accel": cases.args.accel,
                       "memory": cases.args.memory, "out_dir": cases.args.out / name, "snapshot": True, **options})


def what_starts(cases, disk, name, limit=40):
    """What a disk shows when the computer starts it: a finished system, the note about an unfinished one, or nothing."""
    with start(cases, disk, name) as vm:
        try:
            seen = vm.expect(r"did not finish|ferox login: |Linux version|grub rescue> |grub> ", limit * cases.slow)[0]
            if seen == "Linux version":
                seen = vm.expect(r"ferox login: |Kernel panic|emergency", 120 * cases.slow)[0]
        except SerialTimeout:
            seen = "nothing"
        screen = [line for line in (vm.text() + vm.firmware_log()).splitlines() if line.strip()][-3:]
    return {"did not finish": "the note that the installation did not finish", "ferox login: ": "a login",
            "nothing": "no system"}.get(seen, seen), screen


def log_in(cases, vm, password):
    """Log in to an installed system as the first user, become root, and say how the system is."""
    vm.login(USER, password, USER_PROMPT, 300 * cases.slow)
    vm.challenge(USER_PROMPT, 60 * cases.slow)
    vm.send("sudo -i\r")
    vm.expect(r"[Pp]asswor[dt][^\n]*: ", 60 * cases.slow)  # in English or German
    vm.settle()
    vm.send(password + "\r", secret=True)
    vm.challenge(ROOT_PROMPT, 60 * cases.slow)
    vm.run("dmesg -n 1; export SYSTEMD_COLORS=0 SYSTEMD_PAGER= HISTFILE=", timeout=60 * cases.slow)
    _, state = vm.run("timeout 600 systemctl is-system-running --wait", timeout=600 * cases.slow)
    _, root = vm.run("findmnt -no FSTYPE,FSROOT /", timeout=60 * cases.slow)
    return {"state": state, "root": " ".join(root.split())}


HEALTHY = {"state": "running", "root": "btrfs /@"}


def last_reason(output):
    """The lines in which the installer and its tools say why they stopped."""
    lines = output.splitlines()
    end = next((number for number, line in enumerate(lines) if line.startswith(UNFINISHED)), len(lines))
    begin = max((number for number, line in enumerate(lines) if line.startswith("==> ")), default=0)
    return [line for line in lines[begin:end] if line.strip()][:12]


def stopped_at(output):
    found = re.search(r"^It stopped at: (.*)\.$", output, re.MULTILINE)
    return found and found[1]


class Machine:
    """The installed system of one start, with a root shell."""

    def __init__(self, cases, vm, password):
        self.cases, self.vm, self.password = cases, vm, password
        self.health = log_in(cases, vm, password)

    def run(self, command, timeout=120):
        return self.vm.run(command, ROOT_PROMPT, timeout * self.cases.slow)

    def ask(self, command, timeout=120):
        return self.run(command, timeout)[1]

    def do(self, command, timeout=120):
        status, output = self.run(command, timeout)
        if status:
            raise SerialTimeout(f"{command!r} ended with status {status}: {output[-1500:]}")
        return output

    def restore(self, name, more=""):
        return self.run(f"ferox-restore --snapshot {name} --restore --confirm {name} {more}", 300)

    def power_off(self, command="poweroff"):
        self.vm.settle()
        self.vm.send(command + "\r")
        self.vm.wait_exit(180 * self.cases.slow)


def installed(cases, disk, name, **options):
    return start(cases, disk, name, snapshot=False, **options)


def kept_name(output):
    found = re.search(r"The replaced system is (replaced-[0-9-]+)\.", output)
    return found[1] if found else "nothing"


def copy_of(cases, name):
    copy = cases.args.out / f"{name}.img"
    copy_image(cases.base, copy)
    return copy
