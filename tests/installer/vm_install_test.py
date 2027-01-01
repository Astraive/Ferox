#!/usr/bin/env python3
"""Install Ferox from its ISO onto a blank virtual disk, boot that disk, then restore its snapshot.

One run on one firmware and accelerator:
  1. boot the ISO with a blank target disk and a second "sentinel" disk; preview, cancel, install from a printed plan
  2. power off; the sentinel must be byte-identical. With --contents, the image's own list of files, compare the new system
     with it from outside (compare_installed.py, which needs sudo)
  3. boot the target alone, log in as the new user and inspect the installed system
  4. boot the same disk with the other firmware
  5. change the system, restore the first snapshot with ferox-restore, and compare
     after a reboot on the first firmware

Writes receipt.json (INSTALL-VM), restore-receipt.json (RESTORE-VM), facts.json and one directory
of console transcripts for each boot to --out. Exit status: 0 Pass, 1 Fail, 2 Not run.
"""

import argparse
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOOT_TESTS = ROOT / "tests" / "boot"
PROCEDURE = "install-boot-restore-over-serial"
sys.path.insert(0, str(BOOT_TESTS))

sys.path.insert(0, str(ROOT / "image"))
from boot_test import GUEST_FACTS  # noqa: E402
from ferox_image import iso_layout  # noqa: E402
from guest_cases import evidence_pointer  # noqa: E402
from serial_vm import (AcceleratorMismatch, LIVE_PROMPT, ROOT_PROMPT, SerialTimeout, SerialVM,  # noqa: E402
                       VMUnavailable, sha256)

EXIT_STATUS = {"Pass": 0, "Fail": 1, "Not run": 2}
USER = "tester"
USER_PROMPT = rf"\[{USER}@ferox [^\]]*\]\$ "
GIB = 1024 ** 3
TARGET_BYTES = 12 * GIB
SENTINEL_BYTES = 64 * 1024 ** 2
LIVE_ONLY = "/usr/share/ferox/live-only.txt"
SNAPSHOT = "/.snapshots/installed"
RESTORE = "ferox-restore --snapshot installed --restore --confirm installed"


class CheckFailed(Exception):
    """The guest answered, but not with what an installed Ferox must answer."""


class InstallTest:
    def __init__(self, args):
        self.args = args
        # Emulation is many times slower. The limits only end a stuck run.
        self.slow = 1 if args.accel == "kvm" else 8
        self.password = secrets.token_hex(8)
        self.phase = "install"
        self.checks = []
        self.boots = {}
        self.target = args.out / "target.img"
        self.sentinel = args.out / "sentinel.img"

    def check(self, name, ok, detail=""):
        self.checks.append({"phase": self.phase, "name": name, "ok": bool(ok), "detail": str(detail)})
        print(f"[{self.phase}] {'ok  ' if ok else 'FAIL'} {name}{f': {detail}' if detail else ''}", flush=True)
        if not ok:
            raise CheckFailed(f"{name}: {detail}")

    def boot(self, name, **media):
        """Start a VM and keep what identifies it."""
        firmware = media.pop("firmware", self.args.firmware)
        vm = SerialVM(**media, firmware=firmware, accel=self.args.accel, memory=self.args.memory,
                      out_dir=self.args.out / name)
        self.boots[name] = {"firmware": firmware, "vm": vm.identity}
        print(f"[{self.phase}] boot {name} ({firmware}, {self.args.accel})", flush=True)
        return vm

    def ask(self, vm, command, timeout=60, prompt=ROOT_PROMPT):
        """Run a command that must succeed and return its output."""
        status, output = vm.run(command, prompt, timeout * self.slow)
        if status != 0:
            raise CheckFailed(f"{command!r} ended with status {status}: {output}")
        return output

    def stop(self, vm, command, reason):
        vm.settle()
        vm.send(command + "\r")
        vm.wait_exit(120 * self.slow)
        self.check(f"{command} ends the guest cleanly", vm.exit_reason == reason, vm.exit_reason)

    # --- the live system ------------------------------------------------------

    def target_is_untouched(self, vm, when):
        # The image file starts with no blocks at all, so one written byte would show.
        self.ask(vm, "sync")
        blocks = os.stat(self.target).st_blocks
        self.check(f"{when} leaves the target disk untouched", blocks == 0, f"{blocks} blocks written")

    def install(self):
        with self.boot("live", iso=self.args.iso, disks=(self.target, self.sentinel)) as vm:
            vm.challenge(LIVE_PROMPT, 300 * self.slow)
            vm.send("sudo -i\r")
            vm.challenge(ROOT_PROMPT, 60 * self.slow)
            self.ask(vm, "dmesg -n 1")  # keep kernel messages out of the answers
            serials = self.ask(vm, "lsblk -dno SERIAL /dev/vda /dev/vdb").split()
            self.check("the disks are the expected ones", serials == ["ferox-disk0", "ferox-disk1"], serials)
            self.live_only = [line for line in self.ask(vm, f"cat {LIVE_ONLY}").splitlines()
                              if line and not line.startswith("#")]
            self.live_machine_id = self.ask(vm, "cat /etc/machine-id")

            preview = self.ask(vm, "ferox-install --disk /dev/vda", 120)
            self.check("the preview says it wrote nothing", "Nothing was written to /dev/vda." in preview)
            self.target_is_untouched(vm, "preview")

            status, output = vm.run("ferox-install --disk /dev/sr0", timeout=60 * self.slow)
            self.check("the live medium is refused", status == 1 and "not a whole disk" in output, output)

            vm.send("ferox-install --disk /dev/vda --install --keymap us --locale C.UTF-8 --time-zone UTC --no-boot-entry\r")
            for question, answer in (("Name of the first user: ", USER), ("Password for [^\n]*: ", self.password),
                                     ("The same password again: ", self.password),
                                     ("Anything else cancels: ", "/dev/vd")):
                vm.expect(question, 120 * self.slow)
                vm.settle()
                vm.send(answer + "\r", secret=answer == self.password)
            vm.expect(r"Cancelled\.\nNothing was written to /dev/vda\.\n", 60 * self.slow)
            vm.expect(ROOT_PROMPT, 60)
            self.target_is_untouched(vm, "a wrong confirmation")

            vm.send("read -rs PASSWORD\r")
            vm.settle(quiet=1)
            vm.send(self.password + "\r", secret=True)
            vm.expect(ROOT_PROMPT, 60)
            self.ask(vm, f"ferox-install --disk /dev/vda --user {USER} --print-plan >/run/plan", 120)
            self.plan = dict(line.split("=", 1) for line in self.ask(vm, "cat /run/plan").splitlines())
            self.target_is_untouched(vm, "printing the plan")
            install = (f"ferox-install --disk /dev/vda --erase-disk /dev/vda --user {USER} --password-stdin "
                       '--plan /run/{} <<<"$PASSWORD"')
            self.ask(vm, "sed 's/^layout.2.size-mib=.*/layout.2.size-mib=1024/' /run/plan >/run/changed; "
                         "sed 's/^ferox-install-plan=.*/ferox-install-plan=99/' /run/plan >/run/unknown")
            for name, reason in (("changed", "Different: layout.2.size-mib"), ("unknown", "only version 1 is known")):
                status, output = vm.run(install.format(name), timeout=120 * self.slow)
                self.check(f"a plan that is {name} is refused", status == 1 and reason in output, output[-200:])
            self.target_is_untouched(vm, "a refused plan")
            output = self.ask(vm, install.format("plan"), 900)
            done = re.search(r"Ferox is installed on /dev/vda \(root filesystem UUID ([0-9a-f-]{36})\)", output)
            self.check("the installer reports the finished disk", done, output[-300:] if not done else "")
            self.root_uuid = done[1]
            self.check("the password is not in the installer's output", self.password not in output)
            self.check_layout(vm)
            leftovers = self.ask(vm, "findmnt -rno TARGET | grep ferox-install || true")
            self.check("nothing stays mounted", not leftovers, leftovers)
            self.stop(vm, "poweroff", "guest-shutdown")
        self.check("the sentinel disk is byte-identical", sha256(self.sentinel) == self.sentinel_sha256,
                   self.sentinel_sha256)
        self.installed_sha256 = sha256(self.target)
        if self.args.contents:
            compare = [sys.executable, "-B", HERE / "compare_installed.py", "--disk", self.target, "--contents", self.args.contents]
            result = subprocess.run((["sudo", "-n"] if os.geteuid() else []) + compare, capture_output=True, text=True)
            self.check("the installed files differ from the image only as listed, and in every listed way", result.returncode == 0,
                       result.stdout.strip() or result.stderr[-1000:])

    def check_layout(self, vm):
        """The disk has what the plan said, field by field."""
        rows = [line.split() for line in self.ask(
            vm, "udevadm settle; lsblk -bnro PARTN,PARTLABEL,PARTTYPE,START,SIZE,FSTYPE,LABEL /dev/vda").splitlines()][1:]
        rows = [[*row, "", ""][:7] for row in rows]
        found = {f"layout.{row[0]}.{field}": value for row in rows for field, value in (
            ("name", row[1]), ("type", row[2].upper()), ("start-mib", str(int(row[3]) // 2048)), ("size-mib", str(int(row[4]) >> 20)),
            ("file-system", row[5]), ("label", row[6])) if value}
        found["layout.table"] = self.ask(vm, "blkid -p -s PTTYPE -o value /dev/vda")
        mounted = self.ask(vm, "mount -o ro,subvolid=5 /dev/vda3 /mnt && btrfs subvolume list /mnt | sed 's/.* path //'; cat /mnt/@/etc/fstab; umount /mnt")
        subvolumes = {line for line in mounted.splitlines() if line.startswith("@")}
        found["layout.3.subvolumes"] = " ".join(
            f"{line.rsplit('/', 1)[-1].split()[0]}:{line.split()[1]}" for line in mounted.splitlines() if "subvol=/@" in line)
        if subvolumes == {"@", "@home", "@log", "@snapshots", "@snapshots/installed"}:
            found["layout.3.snapshot"] = "/.snapshots/installed"
        found["layout.2.mounted"] = next((line.split()[1] for line in mounted.splitlines() if " vfat " in line), "")
        start = self.ask(vm, "head -c 440 /dev/vda | tr -d '\\0' | wc -c; mount -o ro /dev/vda2 /mnt && ls /mnt/EFI/BOOT /mnt/EFI/ferox; umount /mnt")
        found["layout.boot-code"] = " ".join(
            name for name, there in (("bios", start.split()[0] != "0"), ("uefi", {"BOOTX64.EFI", "grubx64.efi"} <= set(start.split()))) if there)
        planned = {name: value for name, value in self.plan.items() if name.startswith("layout.")}
        self.check("the written layout is the planned one", found == planned,
                   {name: [planned.get(name), found.get(name)] for name in found.keys() | planned.keys()
                    if found.get(name) != planned.get(name)} or f"{len(planned)} fields")

    # --- the installed system -----------------------------------------------------

    def login(self, vm):
        """Log in as the new user, prove the shell, and go on as root through sudo."""
        vm.login(USER, self.password, USER_PROMPT, 300 * self.slow)
        vm.challenge(USER_PROMPT, 60 * self.slow)
        status, output = vm.run("sudo -n true", USER_PROMPT, 60 * self.slow)
        self.check("sudo asks for the password", status != 0, output)
        vm.send("sudo -i\r")
        vm.expect(r"[Pp]assword[^\n]*: ", 60 * self.slow)
        vm.settle()
        vm.send(self.password + "\r", secret=True)
        vm.challenge(ROOT_PROMPT, 60 * self.slow)
        self.check("sudo gives root", self.ask(vm, "id -u") == "0")
        self.ask(vm, "dmesg -n 1")

    def inspect_health(self, vm):
        status, state = vm.run("timeout 600 systemctl is-system-running --wait", timeout=300 * self.slow)
        if type(status) is not int or status != 0:
            self.check("no failed units", False, f"timeout/systemctl is-system-running ended with status {status}: {state}")
        failed = self.ask(vm, "SYSTEMD_COLORS=0 systemctl list-units --failed --plain --no-legend --no-pager")
        self.check("no failed units", not failed and state.splitlines()[-1:] == ["running"], failed or state)
        root = self.ask(vm, "findmnt -no FSTYPE,UUID,FSROOT /").split()
        self.check("the root is the installed Btrfs subvolume", root == ["btrfs", self.root_uuid, "/@"], root)

    def inspect_installed(self, vm):
        self.inspect_health(vm)
        release = self.ask(vm, "cat /etc/os-release")
        self.check("os-release names ferox", re.search(r'^ID="?ferox"?$', release, re.MULTILINE),
                   release.splitlines()[0])
        mounts = self.ask(vm, "for m in /home /var/log /.snapshots /efi; do findmnt -no TARGET,FSROOT $m; done")
        self.check("the other subvolumes and the EFI partition are mounted",
                   [line.split() for line in mounts.splitlines()]
                   == [["/home", "/@home"], ["/var/log", "/@log"], ["/.snapshots", "/@snapshots"], ["/efi", "/"]],
                   " ".join(mounts.split()))
        self.check("the kernel keeps both consoles",
                   "console=tty0 console=ttyS0,115200" in self.ask(vm, "cat /proc/cmdline"))
        firmware = self.ask(vm, "if [ -d /sys/firmware/efi ]; then echo uefi; else echo bios; fi")
        self.check("the firmware is the requested one", firmware == self.args.firmware, firmware)
        machine_id = self.ask(vm, "cat /etc/machine-id")
        self.check("the machine id is new", re.fullmatch(r"[0-9a-f]{32}", machine_id)
                   and machine_id != self.live_machine_id)
        chosen = [self.ask(vm, GUEST_FACTS[name]) for name in ("defaultTarget", "choices")]
        self.check("no desktop and no profile is chosen", chosen == ["multi-user.target", ""], chosen)
        root_account = self.ask(vm, "passwd -S root").split()
        self.check("root is locked", root_account[1] in ("L", "LK"), root_account[1])
        autologin = self.ask(vm, "SYSTEMD_COLORS=0 systemctl cat --no-pager getty@tty1 serial-getty@ttyS0 "
                                 "| grep -e --autologin || true; pgrep -af autologin | grep -v pgrep || true")
        self.check("no automatic login is left", not autologin, autologin)
        live = self.ask(vm, "grep -s ^live: /etc/{passwd,group,shadow,gshadow}; ls -d /home/live 2>/dev/null || true")
        self.check("the live system's user is gone", not live, live)
        # Looked up in the snapshot: a service may create a file of that name again on a later boot.
        left = self.ask(vm, "ls -d " + " ".join(SNAPSHOT + path for path in self.live_only) + " 2>/dev/null || true")
        self.check("no live-only file is left", self.live_only and not left, left or f"{len(self.live_only)} paths")
        self.check("the first snapshot exists and is read-only",
                   self.ask(vm, f"btrfs property get {SNAPSHOT} ro") == "ro=true")
        self.check("the snapshot holds a kernel and its initramfs",
                   self.ask(vm, f"cd {SNAPSHOT}/boot && ls vmlinuz-* initramfs-*.img grub/grub.cfg && cd"))

    def check_record(self, vm):
        """What the installed system says about its origin agrees with the plan, the disk and the image's build receipt."""
        text = self.ask(vm, "cat /var/lib/ferox/installation")
        record = dict(line.split("=", 1) for line in text.splitlines())
        kept = {name: value for name, value in self.plan.items()
                if name.startswith(("image.", "layout.", "settings.")) or name in ("disk.bytes", "disk.sector-bytes")}
        self.check("the record has the plan's image, layout and settings", kept.items() <= record.items(),
                   {name: value for name, value in kept.items() if record.get(name) != value} or f"{len(kept)} lines")
        self.check("the record names this disk", record["written.root-uuid"] == self.root_uuid
                   and record["written.efi-uuid"] == self.ask(vm, "findmnt -no UUID /efi")
                   and record["written.table-uuid"] == self.ask(vm, "lsblk -dno PTUUID /dev/vda"))
        if self.args.build_receipt:
            receipt = json.loads(self.args.build_receipt.read_text())
            with self.args.iso.open("rb") as iso:
                place = iso_layout.files(self.args.iso)[0]["/ferox/x86_64/airootfs.sfs"]
                iso.seek(place["start"])
                payload = hashlib.sha512(iso.read(place["bytes"])).hexdigest()
            self.check("the record names the image of the build receipt",
                       record["image.root-sha512"] == payload and record["image.source"] in json.dumps(receipt)
                       and f"ferox-{record['image.version']}-" in receipt["image"]["filename"], record["image.source"])
        hashed = self.ask(vm, f"grep ^{USER}: /etc/shadow").split(":")[1]
        found = [name for name, secret in (("password", self.password), ("hash", hashed), ("serial number", "ferox-disk0")) if secret in text]
        self.check("the record has no password, hash or serial number", hashed and not found, found)
        state = self.ask(vm, f"stat -c '%U:%G %a' /var/lib/ferox/installation; cmp /var/lib/ferox/installation {SNAPSHOT}/var/lib/ferox/installation && echo same")
        self.check("the record belongs to root and is in the first snapshot", state.split() == ["root:root", "644", "same"], state)

    def first_boot(self):
        with self.boot("installed", disks=(self.target,)) as vm:
            self.login(vm)
            self.inspect_installed(vm)
            self.check_record(vm)
            self.stop(vm, "poweroff", "guest-shutdown")

    def other_firmware_and_restore(self):
        other = "uefi" if self.args.firmware == "bios" else "bios"
        with self.boot(f"installed-{other}", disks=(self.target,), firmware=other) as vm:
            self.login(vm)
            self.inspect_health(vm)
            self.check(f"the same disk also boots with {other}", True)

            self.phase = "restore"
            self.home_nonce = secrets.token_hex(16)
            self.issue_sha256 = self.ask(vm, "sha256sum </etc/issue")
            self.old_root_id = self.ask(vm, "btrfs inspect-internal rootid /")
            self.ask(vm, f"echo {self.home_nonce} >/home/{USER}/sentinel")
            self.ask(vm, "echo changed >>/etc/issue && echo new >/etc/ferox-restore-test && rm /etc/motd")
            self.ask(vm, RESTORE, 300)
            self.stop(vm, "reboot", "guest-reset")

    def after_restore(self):
        with self.boot("restored", disks=(self.target,)) as vm:
            self.login(vm)
            self.inspect_health(vm)
            self.check("the root is a new subvolume",
                       self.ask(vm, "btrfs inspect-internal rootid /") != self.old_root_id)
            self.check("the changed file is back", self.ask(vm, "sha256sum </etc/issue") == self.issue_sha256)
            self.check("the removed file is back and the added one is gone",
                       self.ask(vm, "test -e /etc/motd && test ! -e /etc/ferox-restore-test && echo yes") == "yes")
            self.check("the root is writable", self.ask(vm, "touch /etc/ferox-write-test && echo yes") == "yes")
            self.check("the file in /home survived",
                       self.ask(vm, f"cat /home/{USER}/sentinel") == self.home_nonce)
            self.stop(vm, "poweroff", "guest-shutdown")

    def run(self):
        self.target.unlink(missing_ok=True)
        with self.target.open("wb") as image:
            image.truncate(TARGET_BYTES)
        self.sentinel.write_bytes(secrets.token_bytes(SENTINEL_BYTES))
        self.sentinel_sha256 = sha256(self.sentinel)
        self.install()
        self.phase = "installed"
        self.first_boot()
        self.other_firmware_and_restore()
        self.after_restore()


def repository_state():
    def git(*arguments):
        # The checkout may belong to another user when this runs under sudo.
        return subprocess.run(["git", "-c", f"safe.directory={ROOT}", "-C", ROOT, *arguments],
                              check=True, capture_output=True, text=True).stdout.strip()
    return git("rev-parse", "HEAD"), bool(git("status", "--porcelain", "--untracked-files=no"))


def procedure_revision():
    digest = hashlib.sha256()
    for path in (Path(__file__).resolve(), HERE / "compare_installed.py", BOOT_TESTS / "serial_vm.py"):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def build_receipt(args, test, criterion, phases, iso_sha256, reason):
    revision, dirty = repository_state()
    checks = [check for check in test.checks if check["phase"] in phases]
    failed = [check["name"] for check in checks if not check["ok"]]
    verdict = "Not run" if not checks else "Fail" if failed else "Pass"
    subject = {"kind": args.subject_kind, "identity": args.iso.name}
    if iso_sha256:
        subject["sha256"] = iso_sha256
    identity = next(iter(test.boots.values()), {}).get("vm", {})
    firmware = ", ".join(f"{Path(path).name} sha256 {digest}"
                         for path, digest in identity.get("firmwareFiles", {}).items())
    limitations = [
        "One functional observation of this exact tuple in a virtual machine; not a milestone or release "
        "decision and not evidence about physical hardware.",
        "The installer ran on a blank target disk; vm_choices_test.py replaces earlier systems.",
        "The virtual machine configuration is a proposal, not an owner-approved target.",
    ]
    if criterion == "RESTORE-VM":
        limitations.append("A restore of the first snapshot on a disk that still boots. vm_restore_test.py covers packages, "
                           "boot code, power cuts and systems that do not start.")
    if args.subject_kind == "fixture":
        limitations.append("The subject is a stand-in that exercises the installer and this test. It is not Ferox.")
    if dirty:
        limitations.append("The checkout had local changes on top of the source revision.")
    if verdict == "Not run":
        result = "This part was not reached."
    else:
        result = f"{len(checks) - len(failed)} of {len(checks)} checks passed" + (
            f"; stopped at: {reason}" if verdict == "Fail" else
            f"; installed root filesystem {test.root_uuid}, target disk after installation "
            f"sha256 {test.installed_sha256}, booted without the ISO.")
    facts = args.out / "facts.json"
    observation = {
        "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict,
        "evidencePointer": f"{evidence_pointer()}; facts.json sha256 {sha256(facts)}",
        "result": result,
        "limitations": limitations,
    }
    if verdict != "Pass":
        observation["rationale"] = reason
    return {
        "schemaVersion": "1.0",
        "criterionId": criterion if args.subject_kind == "image" else f"FIXTURE-{criterion}",
        "source": {"revision": revision},
        "subject": subject,
        "target": {
            "id": f"x86-64-qemu-{args.firmware}-{args.accel}",
            "modality": "vm",
            "configuration": f"x86_64 QEMU {identity.get('qemu', 'not started')}, "
                             f"machine {identity.get('machine', 'not started')}, "
                             f"accelerator {identity.get('accelerator', 'not started')} (requested {args.accel}), "
                             f"firmware {args.firmware} [{firmware}], {args.memory} MiB, 2 vCPU, no network card, "
                             f"blank {TARGET_BYTES // GIB} GiB raw virtio target, 64 MiB random sentinel disk",
        },
        "procedure": {"id": PROCEDURE, "revision": procedure_revision()},
        "observation": observation,
    }


def parse_arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--firmware", choices=("bios", "uefi"), required=True)
    parser.add_argument("--accel", choices=("tcg", "kvm"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--memory", type=int, default=3072, metavar="MiB")
    parser.add_argument("--contents", type=Path, help="contents.json.gz of the image; needs sudo without a password")
    parser.add_argument("--build-receipt", type=Path, help="build-receipt.json of the image")
    parser.add_argument("--keep-disks", action="store_true", help="keep the disk images in --out")
    parser.add_argument("--subject-kind", choices=("image", "fixture"), default="image")
    return parser.parse_args(argv)


def stop_on_signal(number, _frame):
    raise KeyboardInterrupt(signal.Signals(number).name)


def main(argv=None):
    args = parse_arguments(argv)
    signal.signal(signal.SIGTERM, stop_on_signal)  # leave receipts when a CI job is cancelled
    args.out.mkdir(parents=True, exist_ok=True)
    for name in ("receipt.json", "restore-receipt.json", "facts.json"):
        (args.out / name).unlink(missing_ok=True)  # never leave an earlier run's evidence behind
    test = InstallTest(args)
    reason, iso_sha256 = None, None
    try:
        iso_sha256 = sha256(args.iso)
        test.run()
    except (OSError, VMUnavailable, AcceleratorMismatch, CheckFailed, SerialTimeout) as error:
        reason = str(error)
    except KeyboardInterrupt as error:
        reason = f"stopped by the operator {error}"
    finally:
        if not args.keep_disks:
            test.target.unlink(missing_ok=True)
            test.sentinel.unlink(missing_ok=True)

    # Once a guest has started, the attempt counts, whatever ended it.
    started = any("accelerator" in boot["vm"] for boot in test.boots.values())
    if reason and started and all(check["ok"] for check in test.checks):
        test.checks.append({"phase": test.phase, "name": "the run goes on", "ok": False, "detail": reason})
    for boot in test.boots:
        transcript = args.out / boot / "transcript.jsonl"
        if transcript.exists():
            test.boots[boot]["transcriptSha256"] = sha256(transcript)
    facts = {"checks": test.checks, "boots": test.boots, "reason": reason}
    (args.out / "facts.json").write_text(json.dumps(facts, indent=2) + "\n", encoding="utf-8")
    for name, criterion, phases in (
            ("receipt.json", "INSTALL-VM", ("install", "installed")),
            ("restore-receipt.json", "RESTORE-VM", ("restore",))):
        receipt = build_receipt(args, test, criterion, phases, iso_sha256, reason)
        (args.out / name).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print(f"{criterion}: {receipt['observation']['verdict']}: {receipt['observation']['result']}")
        print("RECEIPT " + json.dumps(receipt))  # also in the log, where a reviewer can read it without the artifact
    if reason:
        print(f"Stopped at: {reason}")
        return EXIT_STATUS["Fail" if started else "Not run"]
    return EXIT_STATUS["Pass"]


if __name__ == "__main__":
    sys.exit(main())
