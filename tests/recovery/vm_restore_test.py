#!/usr/bin/env python3
"""Install Ferox once, and then take, restore, undo and delete snapshots of it in virtual machines.

    python3 -B tests/recovery/make_packages.py --packages PACKAGES --out packages.img
    python3 -B tests/recovery/vm_restore_test.py --iso ISO --firmware bios --accel kvm --memory 3072 --out OUT --packages packages.img

Each scenario begins with a copy of the same installed disk. What has to survive is judged by preserve_check.py, which needs
sudo without a password, and which writes a receipt of its own into OUT.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "tests/boot"), str(HERE.parents[1] / "tests/installer")]

import disk_contents  # noqa: E402
from disk_contents import fingerprint  # noqa: E402
from guest_cases import main  # noqa: E402
from install_cases import (HEALTHY, USER, USER_PROMPT, Installer, blank, log_in, start, what_starts)  # noqa: E402
from serial_vm import ROOT_PROMPT, SerialTimeout  # noqa: E402

MIB = 1024 ** 2
LISTS = "btrfs subvolume list -u / | awk '{ print $2, $9, $11 }' | sort"
DAMAGE = b"ferox-damage-this-block-of-the-snapshot."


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
    disk_contents.copy(cases.base, copy)
    return copy


# --- The one installation ---------------------------------------------------------------------


def installation(cases):
    """Two installed disks: the one that every scenario copies, and another Ferox that must never change."""
    base, other = blank(cases.args.out / "base.img"), blank(cases.args.out / "other-ferox.img")
    with cases.boot("install", disks=(base, other)) as vm:
        here = Installer(cases, vm)
        results = [here.install(disk)["status"] for disk in ("/dev/vda", "/dev/vdb")]
        here.power_off()
    if results != [0, 0]:
        raise SerialTimeout(f"the installations ended with {results}")
    cases.base, cases.other, cases.password = base, other, here.password


# --- A restore across packages, a kernel and a boot loader ---------------------------------------


def seed(machine):
    """Known files in every place that is kept, and a second disk with a file system that is also labelled ferox."""
    machine.do(r"""mkfs.btrfs --quiet --label ferox /dev/vdb && mkdir -p /mnt/other && mount /dev/vdb /mnt/other
for place in /home/""" + USER + r""" /home/shared /var/log/seed /mnt/other; do
  mkdir -p "$place/deep/er" && cd "$place"
  echo "a letter in $place" >letter; head -c 300000 /dev/urandom >photo; : >empty; echo hidden >".hidden name"
  ln -s letter link; ln photo "second name"; truncate -s 5M sparse; echo x >deep/er/file
  chmod 0600 letter; chmod 4711 photo; chmod 1770 deep; chown """ + USER + r""" letter; chown 1234:4321 photo; chown -h 5 link
  setfattr -n user.comment -v "of $place" letter; touch -d '2001-02-03 04:05:06.7' letter deep; touch -h -d '2002-02-02' link
done; cd; umount /mnt/other""")


def packages(machine):
    return {"list": machine.ask("pacman -Q"), "asked": machine.ask("pacman -Qe"), "needed": machine.ask("pacman -Qd"),
            "check": machine.ask("LC_ALL=C pacman -Qkk 2>&1 | grep -v ' 0 altered files' | grep -v '^backup file'", 300)}


def preserve(cases, action, disk, second, *options):
    command = ["sudo", "-n", sys.executable, "-B", HERE / "preserve_check.py", action, "--disk", disk, "--other", second, *options]
    result = subprocess.run([str(word) for word in command], capture_output=True, text=True)
    print(result.stdout, result.stderr[-2000:], flush=True)
    return result.returncode, result.stdout


def restore_across_updates(cases):
    disk, second = copy_of(cases, "updates"), cases.args.out / "second.img"
    with second.open("wb") as image:
        image.truncate(512 * MIB)
    out, firmware = cases.args.out, cases.args.firmware
    other_firmware = "uefi" if firmware == "bios" else "bios"
    updates = out / "packages.img"  # a machine wants its images for itself
    disk_contents.copy(PACKAGES, updates)
    disks = (disk, second, updates)
    cases.disks = "the installed 12 GiB virtio disk, a 512 MiB disk with a file system labelled ferox, a disk with packages"

    with installed(cases, disk, "before", disks=disks) as vm:
        here = Machine(cases, vm, cases.password)
        first_health = here.health
        seed(here)
        here.do("mkdir -p /var/lib/example && echo 'row 1' >/var/lib/example/rows")
        taken = here.do("ferox-restore --take before --reason 'the test begins'")
        was = {"packages": packages(here), "kernel": here.ask("sha256sum </boot/vmlinuz-linux"), "issue": here.ask("cat /etc/issue")}
        # Two examples of the boundary: a password and a database.
        new = "other" + cases.password
        vm.send(f"chpasswd <<<'{USER}:{new}'\r", secret=True)
        vm.expect(ROOT_PROMPT, 60 * cases.slow)
        here.do("useradd --create-home bert && echo 'row 2' >>/var/lib/example/rows && btrfs --quiet subvolume create /var/lib/machines/inside "
                "&& echo changed >>/etc/issue && echo mine >/etc/ferox-restore-test")
        changes = here.do("mount -o ro /dev/vdc /mnt && pacman -U --noconfirm /mnt/added.pkg.tar.zst /mnt/less.pkg.tar.zst /mnt/linux.pkg.tar.zst "
                          "&& pacman -R --noconfirm nano", 600)
        grub = here.do("""grub-install --version; for t in x86_64-efi:/efi:ferox x86_64-efi:/efi:; do IFS=: read -r p e i <<<"$t"
grub-install --directory=/mnt/grub/$p --target=$p --efi-directory=$e --no-nvram ${i:+--bootloader-id=$i} $([ -n "$i" ] || echo --removable) || exit 1; done
grub-install --directory=/mnt/grub/i386-pc --target=i386-pc /dev/vda && umount /mnt; grep -aoE -m1 '2\\.[0-9]+[-~0-9a-z.]*ubuntu[0-9.]*' /boot/grub/*/normal.mod""", 300)
        now = {"packages": packages(here), "kernel": here.ask("sha256sum </boot/vmlinuz-linux")}
        here.power_off()

    status, _ = preserve(cases, "record", disk, second, "--out", out / "kept-before.json")
    if status:
        raise SerialTimeout("the kept data could not be recorded")

    with installed(cases, disk, "changed", disks=disks) as vm:
        here = Machine(cases, vm, new)
        changed_health = here.health
        lists = here.ask(LISTS)
        looked, preview = here.run("ferox-restore --snapshot before")
        cancelled, _ = here.run("ferox-restore --snapshot before --restore </dev/null")
        missing, said = here.run("ferox-restore --snapshot no-such --restore --confirm no-such")
        same = here.ask(LISTS) == lists
        status, output = here.restore("before")
        kept = kept_name(output)
        listing = here.ask("ferox-restore")
        equal = here.ask(f"mount -o ro,subvolid=5 /dev/vda3 /mnt && diff -r --no-dereference /mnt/@ /mnt/@snapshots/before | head -n 20; "
                         f"cat /mnt/@{kept}/etc/ferox-restore-test; umount /mnt").splitlines()
        here.power_off()
    cases.case("REC-001/preview-and-cancel", "Preview a restore, cancel one, and name a snapshot that does not exist.",
               expected="The list of subvolumes is unchanged, and the preview says what goes, what comes back and how to undo it.",
               require={"preview": 0, "cancelled": 1, "missing": 1, "sameSubvolumes": True, "shown": {
                   "less-999-1": True, "nano-": True, "bert": True, USER: True, "/var/lib/machines": True, "undo": True, "GRUB": True}},
               observed={"preview": looked, "cancelled": cancelled, "missing": missing, "missingSaid": said.splitlines()[-2:], "sameSubvolumes": same,
                         "shown": {word: word in preview for word in ("less-999-1", "nano-", "bert", USER, "/var/lib/machines", "undo", "GRUB")},
                         "text": preview.splitlines()})
    grub_only = [line for line in equal[:-1] if "/boot/grub/" not in line]
    cases.case("REC-001/restore", "Restore the snapshot, and compare the new system with it before the restart.",
               expected="It equals the snapshot, but for GRUB's modules, which belong to the newer boot code. The replaced system can be mounted.",
               require={"status": 0, "differences": [], "replacedCanBeRead": "mine", "taken": True},
               observed={"status": status, "differences": grub_only, "replacedCanBeRead": equal[-1] if equal else "", "said": output.splitlines()[-12:],
                         "taken": "Taken: before." in taken, "listing": listing.splitlines()})

    with installed(cases, disk, "restored", disks=disks) as vm:
        here = Machine(cases, vm, cases.password)
        health = here.health
        back = {"packages": packages(here), "kernel": here.ask("sha256sum </boot/vmlinuz-linux"), "issue": here.ask("cat /etc/issue")}
        example = {"rows": here.ask("cat /var/lib/example/rows"), "account": here.ask("id bert 2>&1 | grep -c 'no such user'"),
                   "homeOfTheAccount": here.ask("stat -c %u /home/bert"), "inner": here.ask("ls -A /var/lib/machines"),
                   "modules": here.ask("lsmod | grep -c ^overlay; uname -r; ls /usr/lib/modules")}
        rows = here.ask(f"mount -o ro,subvolid=5 /dev/vda3 /mnt && tail -n1 /mnt/@{kept}/var/lib/example/rows; ls /mnt/@{kept}/var/lib/machines; umount /mnt")
        again, _ = here.run("mount -o ro /dev/vdc /mnt && pacman -U --noconfirm /mnt/added.pkg.tar.zst; s=$?; umount /mnt; (exit $s)", 300)
        works = here.ask("mtools --version | head -n1; pacman -R --noconfirm mtools >/dev/null && echo removed")
        # The restored files with the newer records, as a tool would leave them that restores only one of the two.
        half = here.ask(f"mkdir -p /run/newer && mount -o ro,subvolid=5 /dev/vda3 /mnt && cp -a /mnt/@{kept}/var/lib/pacman/local /run/newer/; umount /mnt; "
                        "LC_ALL=C pacman --dbpath /run/newer -Qk mtools 2>&1 | tail -n1; rm -rf /run/newer")
        here.power_off()
    cases.case("REC-007/packages", "Add a package, remove one and replace two with pacman, without a network. Restore, and compare pacman's "
               "records, the reasons and its own check of the files with the state before.",
               expected="Nothing differs, and the machine can install the same package again.",
               require={"changedInBetween": True, "differences": [], "installAgain": 0, "removed": True},
               observed={"changedInBetween": all(word in now["packages"]["list"] for word in ("mtools ", "less 999-1", "linux 999-1"))
                         and "nano " not in now["packages"]["list"], "differences": [key for key in was["packages"] if back["packages"][key] != was["packages"][key]],
                         "installAgain": again, "removed": works.endswith("removed"), "check": back["packages"]["check"].splitlines()[:5],
                         "packages": len(back["packages"]["list"].splitlines()), "said": changes.splitlines()[-4:]},
               limits=("The replaced packages are the locked ones, packed again as version 999 with one changed file.",))
    cases.case("REC-007/files-without-records", "Check the restored files against the newer records of the replaced system.",
               expected="The same check reports the difference, so it would have noticed one.",
               require={"reported": True}, observed={"reported": bool(re.search(r"[1-9][0-9]* missing file", half)), "said": half})
    cases.case("INS-002/examples", "Look at a password, an account, a database and a subvolume of its own that changed after the snapshot.",
               expected="As docs/architecture/rollback-boundary.md says: the old password is valid, the account is gone but not its home, the newer row "
                        "is only in the replaced system, and the inner subvolume stays there.",
               require={"oldPasswordIsValid": True, "rows": "row 1", "accountIsGone": "1", "innerSubvolume": "", "replaced": ["row 2", "inside"]},
               observed={"oldPasswordIsValid": True, "rows": example["rows"], "accountIsGone": example["account"],
                         "ownerOfItsHome": example["homeOfTheAccount"], "innerSubvolume": example["inner"], "replaced": rows.splitlines()})

    # The other firmware uses the other boot code on the same disk.
    with start(cases, disk, "restored-other-firmware", firmware=other_firmware) as vm:
        other_health = Machine(cases, vm, cases.password).health
    cases.case("REC-005/updates", "Install another kernel and the boot code of another GRUB after the snapshot, start that, restore, and start on both firmwares.",
               expected="Both reach a login with the restored versions, without extra commands.",
               require={"before": HEALTHY, "changed": HEALTHY, "kernelChanged": True, "grubChanged": 2, "kernelIsBack": True, "restored": HEALTHY, "otherFirmware": HEALTHY},
               observed={"before": first_health, "changed": changed_health, "kernelChanged": now["kernel"] != was["kernel"],
                         "kernelIsBack": back["kernel"] == was["kernel"], "restored": health, "otherFirmware": other_health, "grub": grub.splitlines()[:1] + grub.splitlines()[-2:],
                         "grubChanged": grub.count("ubuntu"),
                         "modules": example["modules"].split()},
               limits=("The other GRUB is Ubuntu's. The other kernel is the same one with bytes behind its end.",))

    # Another program judges what had to survive, from outside.
    receipt = out / "judged-run.json"
    receipt.write_text(json.dumps(cases.receipts[-1]))
    status, _ = preserve(cases, "compare", disk, second, "--before", out / "kept-before.json", "--run", receipt, "--out", out)
    damaged = cases.args.out / "damaged.img"
    disk_contents.copy(disk, damaged)
    with installed(cases, damaged, "damage") as vm:
        here = Machine(cases, vm, cases.password)
        here.do(f"chmod 0644 /home/shared/letter; touch -r /home/{USER}/photo /run/t; printf x | dd of=/home/{USER}/photo bs=1 seek=7 conv=notrunc status=none; "
                f"touch -r /run/t /home/{USER}/photo; rm /var/log/seed/empty")
        here.power_off()
    (out / "damaged").mkdir(exist_ok=True)
    found, said = preserve(cases, "compare", damaged, second, "--before", out / "kept-before.json", "--run", receipt, "--out", out / "damaged",
                           "--criterion", "REC-006/damaged-copy")
    for path in (out / "damaged").iterdir():
        path.unlink()  # a Fail that was wanted is not a receipt about the image
    cases.case("REC-006/separate-check", "Let a program that shares no code with the restore compare /home, the seeded logs and the second disk from outside, "
               "and then do the same with a copy in which one byte, one mode and one file were changed.",
               expected="Everything that has to stay is identical, and each change of the copy is reported.",
               require={"kept": 0, "damagedCopy": 1, "reported": {"byte": True, "mode": True, "lost": True}},
               observed={"kept": status, "damagedCopy": found, "reported": {"byte": f"home: {USER}/photo: another sha256" in said,
                                                                         "mode": "home: shared/letter: another mode" in said,
                                                                         "lost": "log: seed/empty: lost" in said}})
    damaged.unlink()

    # The restore was the wrong choice.
    with installed(cases, disk, "undo", disks=disks) as vm:
        here = Machine(cases, vm, cases.password)
        in_use, refused = here.run(f"ferox-restore --delete {kept} </dev/null")
        copied = here.ask(f"mount -o ro,subvolid=5 /dev/vda3 /mnt && cp /mnt/@{kept}/etc/ferox-restore-test /root/ && umount /mnt; cat /root/ferox-restore-test")
        here.do("head -c 100M /dev/urandom >/opt/only-here && sync -f /")
        status, output = here.restore(kept)
        second_kept = kept_name(output)
        # This computer still runs from the system that was just set aside.
        running, running_said = here.run(f"ferox-restore --delete {second_kept} --confirm {second_kept}")
        here.power_off()
    with installed(cases, disk, "undone", disks=disks) as vm:
        here = Machine(cases, vm, new)
        undone = {"health": here.health, "packages": here.ask("pacman -Q") == now["packages"]["list"], "issue": here.ask("tail -n1 /etc/issue"),
                  "rows": here.ask("tail -n1 /var/lib/example/rows"), "home": here.ask(f"cat /home/{USER}/letter")}
        space = [int(here.ask("df --output=avail -B1 / | tail -n1"))]
        deleted = [here.run(f"ferox-restore --delete {name} --confirm {name}", 300)[0] for name in (kept, second_kept)]
        space.append(int(here.ask("df --output=avail -B1 / | tail -n1")))
        listing = here.ask("ferox-restore")
        here.power_off()
    with start(cases, disk, "after-deleting") as vm:
        last = Machine(cases, vm, new).health
    cases.case("REC-010/undo", "Copy one file out of the replaced system, restore that system, restart, and delete both replaced systems.",
               expected="The changed files are there again, /home is unchanged, the deletion frees space, and the running system still starts.",
               require={"copied": "mine", "status": 0, "undone": {"health": HEALTHY, "packages": True, "issue": "changed", "rows": "row 2",
                                                                "home": f"a letter in /home/{USER}"},
                        "deleted": [0, 0], "freed": True, "systemsLeft": 0, "after": HEALTHY, "cancelledDeletion": 1, "deletionInUse": [1, True]},
               observed={"copied": copied, "status": status, "undone": undone, "deleted": deleted, "freed": space[1] > space[0] + 50 * MIB,
                         "bytes": space, "systemsLeft": listing.count("replaced-2"), "after": last, "cancelledDeletion": in_use,
                         "cancelledSaid": refused.splitlines()[-2:], "deletionInUse": [running, "is in use" in running_said]})
    for path in (disk, second, updates):
        path.unlink()
    cases.disks = ""


# --- Power cuts during a restore --------------------------------------------------------------------

STEPS = {"Reading all of the snapshot": 1, "Making a writable copy": 0, "Exchanging the two systems": 0, "Keeping the replaced system": 0}


def power_cuts(cases):
    for name, delay in {**STEPS, "after the last step": 0}.items():
        disk = copy_of(cases, "cut")
        with installed(cases, disk, "cut-prepare") as vm:
            here = Machine(cases, vm, cases.password)
            here.do("ferox-restore --take good && echo newer >/etc/ferox-cut-test && sync -f /")
            here.power_off()
        with installed(cases, disk, "cut-now", lossy=True) as vm:
            here = Machine(cases, vm, cases.password)
            vm.settle()
            vm.send("ferox-restore --snapshot good --restore --confirm good\r")
            vm.cut_at(r"^Restored: good\." if name not in STEPS else rf"^==> {re.escape(name)}\n", 300 * cases.slow, delay)
        with installed(cases, disk, "cut-after") as vm:
            here = Machine(cases, vm, cases.password)
            system = "the newer one" if here.ask("cat /etc/ferox-cut-test 2>/dev/null") == "newer" else "the snapshot's"
            whole = here.ask("ferox-restore")
            status, output = here.restore("good")
            after = here.ask("ferox-restore")
            here.power_off()
        with start(cases, disk, "cut-last") as vm:
            here2 = Machine(cases, vm, cases.password)
            last = {"health": here2.health, "newer": here2.ask("cat /etc/ferox-cut-test 2>/dev/null")}
        cases.case(f"REC-002/cut-{re.sub('[^a-z]+', '-', name.lower())}", f"Cut the power of a restore: {name}. Start the disk, and restore again.",
                   expected="It starts into one of the two complete systems, says so when something was left over, and the second restore succeeds.",
                   require={"starts": HEALTHY, "again": 0, "nothingLeftOver": True, "last": {"health": HEALTHY, "newer": ""}},
                   observed={"starts": here.health, "system": system, "again": status, "toldOfTheCut": "was cut off" in whole,
                             "clearedUp": [line for line in output.splitlines() if line.startswith("Cleared up")],
                             "nothingLeftOver": "was cut off" not in after, "last": last, "events": vm_events(cases, "cut-now")})
        disk.unlink()

    # The steps that the guide had before: between the second and the third command there is no system.
    disk = copy_of(cases, "manual")
    with installed(cases, disk, "manual-cut", lossy=True) as vm:
        here = Machine(cases, vm, cases.password)
        here.do("mount -o subvolid=5 /dev/vda3 /mnt && mv /mnt/@ /mnt/@broken && btrfs filesystem sync /mnt")
        vm.cut_power("after the second of the old manual steps")
    starts, screen = what_starts(cases, disk, "manual-start")
    cases.case("REC-002/manual-steps", "Do the same with the manual steps that the guide had before, and cut after the second one.",
               expected="The disk does not start, so this test can see the fault.", require={"starts": True},
               observed={"starts": starts != "a login", "shown": starts, "screen": screen})
    disk.unlink()


def vm_events(cases, name):
    """What the test did to a machine, from its trace."""
    trace = (cases.args.out / name / "transcript.jsonl").read_text().splitlines()
    return [event["content"] for event in map(json.loads, trace) if event["direction"] == "note"][-2:]


# --- The boot menu --------------------------------------------------------------------------------------


def boot_menu(cases):
    disk = copy_of(cases, "menu")
    # Everything in the snapshot, by content, owner, mode and time.
    digest = ("cd {} && {{ find . -xdev -printf '%P %y %m %U %G %T@ %l\\n'; find . -xdev -type f -print0 | sort -z | xargs -0 sha256sum; }} | sort | sha256sum; cd")
    with installed(cases, disk, "menu-prepare") as vm:
        here = Machine(cases, vm, cases.password)
        here.do("ferox-restore --take good --reason 'the last one that worked'")
        before = here.ask(digest.format("/.snapshots/good"), 300)
        here.do("head -c 1000 /dev/urandom >/boot/initramfs-linux.img && sync -f /")
        here.power_off()

    def choose(vm, name):
        """Open the list of snapshots over the serial line and start one."""
        vm.expect(r"Snapshots \(press s\)", 120 * cases.slow)
        vm.settle(quiet=1)
        vm.send("s")
        listed = vm.expect(rf"{name} \(linux\)", 60 * cases.slow)
        vm.settle(quiet=1)
        vm.send("\r")  # the first in the list, which is in the order of the names
        vm.expect(rf"Starting the snapshot {name}", 60 * cases.slow)
        return listed[0]

    broken, _ = what_starts(cases, disk, "menu-broken")
    with installed(cases, disk, "menu-snapshot") as vm:
        choose(vm, "good")
        vm.login(USER, cases.password, USER_PROMPT, 300 * cases.slow)
        greeting = "This is the snapshot good, started for this time only." in vm.text()
        # log_in() expects the ordinary root, so the shell is opened here.
        vm.challenge(USER_PROMPT, 60 * cases.slow)
        vm.send("sudo -i\r")
        vm.expect(r"[Pp]assword[^\n]*: ", 60 * cases.slow)
        vm.settle()
        vm.send(cases.password + "\r", secret=True)
        vm.challenge(ROOT_PROMPT, 60 * cases.slow)

        def ask(command, timeout=300):
            return vm.run(command, ROOT_PROMPT, timeout * cases.slow)[1]
        ask("dmesg -n 1; export SYSTEMD_COLORS=0 SYSTEMD_PAGER=")
        state = ask("timeout 600 systemctl is-system-running --wait; systemctl list-units --failed --plain --no-legend --no-pager", 700)
        root = ask("findmnt -no FSTYPE /")
        written = ask("echo changed >/etc/ferox-menu-test && rm /etc/motd /usr/bin/less && echo kept >/home/ferox-menu-test && echo written")
        during = ask(digest.format("/.snapshots/good"))
        listing = ask("ferox-restore")
        status, output = vm.run("ferox-restore --delete good --confirm good", ROOT_PROMPT, 120 * cases.slow)
        restored, said = vm.run("ferox-restore --snapshot good --restore --confirm good", ROOT_PROMPT, 300 * cases.slow)
        vm.settle()
        vm.send("poweroff\r")
        vm.wait_exit(180 * cases.slow)
    with installed(cases, disk, "menu-after") as vm:
        here = Machine(cases, vm, cases.password)
        after = {"health": here.health, "snapshot": here.ask(digest.format("/.snapshots/good"), 300) == before,
                 "session": here.ask("ls /etc/ferox-menu-test 2>/dev/null; ls /etc/motd /usr/bin/less /home/ferox-menu-test").split()}
        deleted = here.run("ferox-restore --delete good --confirm good", 300)[0]
        here.power_off("reboot")
    cases.case("REC-003/start-a-snapshot", "Destroy the current initramfs, choose the last good snapshot in the boot menu over the serial line, change "
               "files in that session, and restore the snapshot from there.",
               expected="It reaches a login that says what it is. The snapshot stays the same, the session's changes to the system are gone after the "
                        "restart, and the restored system starts.",
               require={"brokenStarts": False, "greeting": True, "root": "overlay", "state": "running", "written": "written", "sameDuring": True,
                        "listedAsInUse": True, "deletionRefused": True, "restored": 0,
                        "after": {"health": HEALTHY, "snapshot": True, "session": ["/etc/motd", "/home/ferox-menu-test", "/usr/bin/less"]}},
               observed={"brokenStarts": broken == "a login", "brokenShows": broken, "greeting": greeting, "root": root, "state": state, "written": written,
                         "sameDuring": during == before, "listedAsInUse": bool(re.search(r"good .*in use now", listing)),
                         "deletionRefused": status == 1 and "is in use" in output, "restored": restored, "said": said.splitlines()[-4:],
                         "after": {**after, "session": sorted(after["session"])}})

    with start(cases, disk, "menu-deleted") as vm:
        vm.expect(r"Snapshots \(press s\)", 120 * cases.slow)
        vm.settle(quiet=1)
        vm.send("s")
        vm.expect(r"installed \(linux\)", 60 * cases.slow)
        vm.settle(quiet=1)
        menu = vm.text()
        vm.send("\x1b")
        vm.settle(quiet=2)
        vm.send("\r")
        still = Machine(cases, vm, cases.password).health
    cases.case("REC-003/deleted-snapshot", "Delete that snapshot, and look at the menu of the next start.",
               expected="Its entry is gone, and the current system still starts.",
               require={"deleted": 0, "entry": False, "starts": HEALTHY}, observed={"deleted": deleted, "entry": "good (linux)" in menu, "starts": still})
    disk.unlink()


# --- Systems that do not start --------------------------------------------------------------------------

BREAKS = {"no-kernel": "rm /boot/vmlinuz-linux", "damaged-initramfs": "truncate -s 5M /boot/initramfs-linux.img",
          "wrong-fstab": "sed -i 's/^UUID=[^ ]* /UUID=00000000-0000-0000-0000-000000000000 /' /etc/fstab",
          "deleted-library": "perl -e 'unlink \"/usr/lib/libc.so.6\" or die; syscall(162)'"}  # and sync(2), while a program can still run


def from_the_live_medium(cases):
    disk, other = copy_of(cases, "broken"), cases.other
    other_before = fingerprint(other)
    cases.disks = "the installed disk, and another disk with an installed Ferox"
    with installed(cases, disk, "live-prepare") as vm:
        here = Machine(cases, vm, cases.password)
        here.do("ferox-restore --take good && echo precious >/home/precious")
        here.power_off()
    results = {}
    for name, command in BREAKS.items():
        with installed(cases, disk, f"break-{name}") as vm:
            here = Machine(cases, vm, cases.password)
            healthy = here.health
            here.do(f"{command} && {{ sync -f / 2>/dev/null; true; }}")
            # Without the library no program can be started any more, so the power goes instead. Everything is on the disk.
            vm.cut_power("after the system was broken")
        shows, screen = what_starts(cases, disk, f"broken-{name}", limit=60)
        with cases.boot(f"live-{name}", disks=(disk, other)) as vm:
            live = Installer(cases, vm)
            unclear, said = live.run("ferox-restore --snapshot good --restore --confirm good", 120)
            status, output = live.run("ferox-restore --disk /dev/vda --snapshot good --restore --confirm good", 300)
            live.power_off()
        results[name] = {"healthyBefore": healthy == HEALTHY, "broken": shows != "a login", "shows": shows, "screen": screen[-1:],
                         "hasToChoose": unclear == 1 and "Choose one with --disk" in said, "restored": status, "said": output.splitlines()[-4:]}
    with start(cases, disk, "live-last") as vm:
        here = Machine(cases, vm, cases.password)
        last = {"health": here.health, "home": here.ask("cat /home/precious")}
    names = list(BREAKS)
    for number, name in enumerate(names):
        # The next round begins by starting the disk that this one restored.
        starts = results[names[number + 1]]["healthyBefore"] if number + 1 < len(names) else last["health"] == HEALTHY
        cases.case(f"REC-004/{name}", f"Break the installed system: {name}. Restore it from the live medium, take the medium away, and start.",
                   expected="It did not start before, and reaches a login afterwards. With two Ferox disks the person has to choose.",
                   require={"healthyBefore": True, "broken": True, "hasToChoose": True, "restored": 0, "startsAgain": True},
                   observed={**results[name], "startsAgain": starts})
    cases.case("REC-004/other-data", "Compare the other Ferox disk with what it held before, and look at a file in /home.",
               expected="Only the chosen disk changed, and /home is unchanged.", require={"otherDiskUnchanged": True, "home": "precious"},
               observed={"otherDiskUnchanged": fingerprint(other) == other_before, "home": last["home"]})
    disk.unlink()
    cases.disks = ""


# --- Restores that cannot be completed --------------------------------------------------------------------


def refusals(cases):
    disk = copy_of(cases, "faults")
    results = {}

    def attempt(here, name, reason, before="true", after="true", snapshot="good"):
        here.ask(before, 300)
        lists = here.ask(LISTS)
        status, output = here.restore(snapshot)
        results[name] = {"refused": status == 1, "reason": reason in output, "sameSubvolumes": here.ask(LISTS) == lists, "said": output.splitlines()[-6:]}
        here.ask(after, 300)

    with installed(cases, disk, "faults-prepare") as vm:
        here = Machine(cases, vm, cases.password)
        # A file with a pattern that can be found in the image from outside, and damaged there.
        here.do(f"yes '{DAMAGE.decode()}' | head -c 1M >/opt/pattern && ferox-restore --take damaged && rm /opt/pattern && ferox-restore --take good")
        here.do("mv /boot/vmlinuz-linux /root/ && ferox-restore --take no-kernel && mv /root/vmlinuz-linux /boot/ && btrfs subvolume snapshot / /.snapshots/writable")
        here.power_off()
    with disk.open("r+b") as image:
        data, places = b"", 0
        for position in range(0, disk.stat().st_size, 16 * MIB):
            image.seek(position)
            data = image.read(16 * MIB)
            if (at := data.find(DAMAGE)) >= 0:
                image.seek(position + at + 5)
                image.write(b"OTHER")
                places += 1
    with installed(cases, disk, "faults") as vm:
        here = Machine(cases, vm, cases.password)
        fill = ("while [ $(btrfs filesystem usage --raw / | sed -n 's/.*min: \\([0-9]*\\).*/\\1/p') -gt 400000000 ]; do n=$((n+1)); "
                "fallocate -l 300M /home/filler-$n || break; sync -f /; done")
        attempt(here, "full-disk", "is free on", before=fill)
        lists = here.ask(LISTS)
        full_take = here.run("ferox-restore --take more")
        results["snapshot-on-a-full-disk"] = {"refused": full_take[0] == 1, "reason": "is free on" in full_take[1],
                                              "sameSubvolumes": here.ask(LISTS) == lists, "said": full_take[1].splitlines()[-3:]}
        here.ask("rm /home/filler-*; sync -f /; btrfs filesystem sync /")
        attempt(here, "no-kernel", "it has no kernel", snapshot="no-kernel")
        attempt(here, "writable-snapshot", "it can be written", snapshot="writable")
        attempt(here, "damaged-snapshot", "the snapshot is damaged", snapshot="damaged")
        # A boot code that belongs to neither system, and an EFI partition without room for a new one.
        attempt(here, "boot-code-of-neither", "belongs neither to this snapshot nor to the current system",
                before="cp -a /efi/EFI /run/efi; echo other >>/efi/EFI/BOOT/BOOTX64.EFI; fallocate -l 600M /efi/filler; dd if=/dev/zero of=/efi/filler bs=1M 2>/dev/null; sync",
                after="rm /efi/filler; cp -a /run/efi/. /efi/EFI/; sync")
        attempt(here, "no-efi-partition", "has no EFI partition of Ferox", before="umount /efi; sfdisk --part-label --force /dev/vda 2 other 2>/dev/null; sync; udevadm settle",
                after="sfdisk --part-label --force /dev/vda 2 ferox-efi 2>/dev/null; sync; udevadm settle; mount /efi")
        # The disk stops taking writes. Btrfs then gives up writing for good, and says so.
        vm.fail(0, "write")
        here.ask("echo x >/etc/ferox-write; timeout 60 sync -f /; timeout 60 btrfs filesystem sync /", 300)
        vm.heal(0)
        here.ask("true")
        status, output = here.restore("good")
        results["read-only-file-system"] = {"refused": status == 1, "reason": "is read-only" in output, "sameSubvolumes": True, "said": output.splitlines()[-4:]}
        vm.cut_power("because a file system that stopped writing cannot be shut down in order")
    with installed(cases, disk, "faults-after") as vm:
        here = Machine(cases, vm, cases.password)
        still = here.health
        # The boot code still fits, but nothing more can be written beside it. It stays full until the disk was started.
        room = here.ask("fallocate -l 600M /efi/filler 2>/dev/null; dd if=/dev/zero of=/efi/filler bs=1M 2>/dev/null; sync; df --output=avail /efi | tail -n1")
        full, full_output = here.restore("good")
        here.power_off()
    full_starts = {}
    for firmware in ("bios", "uefi"):
        with start(cases, disk, f"faults-full-efi-{firmware}", firmware=firmware) as vm:
            here = Machine(cases, vm, cases.password)
            full_starts[firmware] = {**here.health, "room": here.ask("df --output=avail /efi | tail -n1").strip()}
    with installed(cases, disk, "faults-again") as vm:
        here = Machine(cases, vm, cases.password)
        here.do("rm /efi/filler && sync -f /efi")
        status, output = here.restore("good")
        here.power_off()
    with start(cases, disk, "faults-restored") as vm:
        after = Machine(cases, vm, cases.password).health
    cases.case("REC-009/refusals", "Try to restore with a full disk, without a kernel in the snapshot, from a snapshot that can be written, from a damaged one, "
               "with boot code that belongs to neither system and a full EFI partition, without the EFI partition, and on a file system that an error made read-only.",
               expected="Each is refused before a change with a reason, and the current system still starts.",
               require={"results": {name: {"refused": True, "reason": True, "sameSubvolumes": True} for name in results}, "count": 8, "damagedPlaces": True, "starts": HEALTHY},
               observed={"results": {name: {key: value for key, value in result.items() if key != "said"} for name, result in results.items()}, "count": len(results),
                         "said": {name: result["said"] for name, result in results.items()}, "damagedPlaces": places > 0, "starts": still})
    cases.case("REC-005/full-efi-partition", "Fill the EFI partition while the boot code on it still fits, restore, and start the disk on both firmwares.",
               expected="The restore succeeds, because it never writes there, and both starts end at a login with the partition still full.",
               require={"room": "0", "status": 0, "starts": {firmware: {**HEALTHY, "room": "0"} for firmware in ("bios", "uefi")}},
               observed={"room": room.strip(), "status": full, "starts": full_starts, "said": full_output.splitlines()[-4:]})
    cases.case("REC-009/without-the-fault", "Take the faults away and try again.", expected="The restore succeeds, and the system starts.",
               require={"status": 0, "starts": HEALTHY}, observed={"status": status, "starts": after, "said": output.splitlines()[-4:]})
    cases.case("REC-008/little-space", "Take a snapshot on a full disk.", expected="It is refused with a reason.",
               require={"refused": True, "reason": True}, observed=results["snapshot-on-a-full-disk"])
    disk.unlink()


# --- Signals ------------------------------------------------------------------------------------------------

# Restore again and again, and send a signal so many milliseconds after the line of the exchange. Prints the end of each run,
# whether the replaced system is still there by its number, and whether something was left over.
SIGNALS = r"""cat >/run/signals <<'END'
top=/run/signals-top; mkdir -p $top; mount -o subvolid=5 /dev/vda3 $top
number=0
for delay in 0 0 0 1 2 3 5 8 13 20 30 50; do
  number=$((number + 1)); [ $((number % 2)) = 0 ] && signal=INT || signal=TERM
  old=$(btrfs inspect-internal rootid $top/@); : >/run/signals-log
  (n=0; until grep -q '==> Exchanging' /run/signals-log || [ $((n += 1)) -gt 60000 ]; do :; done; sleep 0.0$(printf %02d $delay); pkill -$signal --oldest --full '^bash [^ ]*/ferox-restore ') &
  ferox-restore --snapshot good --restore --confirm good >/run/signals-log 2>&1; status=$?; wait
  new=$(btrfs inspect-internal rootid $top/@); there=no
  for place in $top/@ $top/@replaced-*; do [ "$(btrfs inspect-internal rootid $place)" = "$old" ] && there=yes; done
  [ "$new" = "$old" ] && restored=no || restored=yes
  said=nothing; grep -q '^Restored: good\.' /run/signals-log && said=yes; grep -q '^Not restored\.' /run/signals-log && said=no
  left=no; [ -e $top/@restoring ] && left=yes
  echo "run $signal $delay status=$status there=$there restored=$restored said=$said left=$left"
done
umount $top
END
bash /run/signals"""


def signals(cases):
    disk = copy_of(cases, "signals")
    with installed(cases, disk, "signals") as vm:
        here = Machine(cases, vm, cases.password)
        here.do("ferox-restore --take good && echo newer >/etc/ferox-signal-test")
        output = here.ask(SIGNALS, 900)
        here.power_off()
    with start(cases, disk, "signals-after") as vm:
        after = Machine(cases, vm, cases.password).health
    runs = [dict(word.split("=") for word in line.split()[3:]) for line in output.splitlines() if line.startswith("run ")]
    cases.case("REC-009/signals-at-the-exchange", "Restore twelve times, and send SIGTERM or SIGINT 0 to 50 ms after the line that announces the exchange.",
               expected="The system that was current before each run is still on the disk, the message says what was done, and the disk starts.",
               require={"runs": 12, "lost": 0, "wrongMessage": 0, "leftOver": 0, "starts": HEALTHY},
               observed={"runs": len(runs), "lost": sum(run["there"] != "yes" for run in runs), "wrongMessage": sum(run["restored"] != run["said"] for run in runs),
                         "leftOver": sum(run["left"] != "no" for run in runs), "restored": sum(run["restored"] == "yes" for run in runs), "starts": after,
                         "said": output.splitlines()[-12:]})
    disk.unlink()


def finish(cases):
    cases.base.unlink()
    cases.other.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--packages", type=Path, required=True)
    own, rest = parser.parse_known_args()
    PACKAGES = own.packages
    sys.exit(main(__doc__, __file__, [installation, restore_across_updates, power_cuts, boot_menu, from_the_live_medium, refusals, signals, finish], rest))
