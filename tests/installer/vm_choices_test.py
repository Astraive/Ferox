#!/usr/bin/env python3
"""Install in place of an earlier system, and with the choices of the installer. Then enter the system in the ways that a person has.

    sudo python3 -B tests/installer/disk_contents.py CONTENTS windows linux-lvm old-mbr stale-raid
    python3 -B tests/installer/vm_choices_test.py --iso ISO --firmware bios --accel kvm --memory 3072 --out OUT --contents CONTENTS

One disk is installed first. Every scenario after that begins with a copy of it, or throws its writes away.
"""
import argparse
import json
from pathlib import Path
import re
import secrets
import sys
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "tests/boot"), str(HERE)]

from disk_contents import copy, fingerprint  # noqa: E402
from guest_cases import main  # noqa: E402
from install_cases import (FINISHED, HEALTHY, STAGES, USER, USER_PROMPT, Installer, Machine, blank, copy_of, installed, log_in,  # noqa: E402
                           start)
from serial_vm import ROOT_PROMPT, SerialTimeout  # noqa: E402

TEXT = "/usr/share/ferox/recovery.txt"
# The commands of that text, in its order. test_recovery_text.py compares both, and the scenario `text` runs what the text says.
LIST, SHOW, RESTORE, REBOOT, DISK_LIST, DISK_SHOW, CHOOSE, TAKE, DELETE = COMMANDS = (
    "sudo ferox-restore",
    "sudo ferox-restore --snapshot NAME",
    "sudo ferox-restore --snapshot NAME --restore",
    "sudo reboot",
    "sudo ferox-restore --disk DISK",
    "sudo ferox-restore --disk DISK --snapshot NAME",
    "sudo ferox-restore --disk DISK --snapshot NAME --restore",
    'sudo ferox-restore --take NAME --reason "REASON"',
    "sudo ferox-restore --delete NAME")


def commands_in(text):
    return tuple(line.strip() for line in text.splitlines() if line.startswith("    sudo "))


def installation(cases):
    """The disk that the others start from, and a second Ferox, which only has to stay as it is."""
    base, other = blank(cases.args.out / "base.img"), blank(cases.args.out / "other-ferox.img")
    with cases.boot("install", disks=(base, other)) as vm:
        here = Installer(cases, vm)
        results = [here.install(disk)["status"] for disk in ("/dev/vda", "/dev/vdb")]
        here.power_off()
    if results != [0, 0]:
        raise SerialTimeout(f"the installations ended with {results}")
    cases.base, cases.other, cases.password, cases.base_was = base, other, here.password, fingerprint(base)


# --- In place of an earlier system ------------------------------------------------------------

EARLIER = ("windows", "linux-lvm", "old-mbr", "stale-raid", "ferox")
OLD = "SYSTEM|Windows|OTHER_EFI|other-root|old-boot|old-home|made-up|Microsoft|LVM2|raid"
# Everything that wipefs or blkid would find on the disk or in a partition, at any place where they look.
SIGNATURES = {("", "gpt"), ("", "PMBR"), ("2", "vfat"), ("3", "btrfs")}


def replaced(cases):
    disks = []
    for name in EARLIER:
        disks.append(cases.args.out / f"earlier-{name}.img")
        copy(cases.base if name == "ferox" else CONTENTS / f"{name}.img", disks[-1])
    cases.disks = "disks that held " + ", ".join(EARLIER)
    seen = {}
    with cases.boot("replace", disks=tuple(disks)) as vm:
        here = Installer(cases, vm)
        for number, name in enumerate(EARLIER):
            disk = f"/dev/vd{chr(ord('a') + number)}"
            before = fingerprint(disks[number])
            member = name in ("linux-lvm", "stale-raid")
            refused, said = here.run(f"ferox-install --disk {disk}", 120)
            untouched = fingerprint(disks[number]) == before
            more = "--erase-set-member" if member else ""
            preview = here.ask(f"ferox-install --disk {disk} {more}", 120)
            result = here.install(disk, more)
            rows = here.ask(f"udevadm settle; wipefs --noheadings --output DEVICE,TYPE,LABEL {disk} {disk}[0-9]*")
            found = {(match[1], match[2]) for match in re.finditer(r"^vd[a-z](\d?) +(\S+)", rows, re.MULTILINE)}
            rows += "\n" + here.ask(f"for n in {disk} {disk}[0-9]*; do blkid -p -o export $n; done; lsblk -nro NAME,LABEL,PARTLABEL,FSTYPE {disk}")
            files = here.ask(f"mount -o ro {disk}2 /mnt && (cd /mnt && find . -type f | sort); umount /mnt")
            seen[name] = {"refusedWithoutTheOption": refused == 1 and "--erase-set-member accepts it" in said if member else refused == 0,
                          "previewChangedNothing": untouched, "saysNotErasedForGood": "not securely erased" in preview,
                          "status": result["status"], "finished": bool(re.search(FINISHED, result["output"])), "left": result["left"], "rows": rows.splitlines()[:12],
                          "signatures": sorted("".join(pair) for pair in found), "old": sorted(set(re.findall(OLD, rows))),
                          "startFiles": files.split(), "shown": [line.strip() for line in preview.splitlines() if line.startswith("      holds")]}
        here.power_off()
        password = here.password
    for number, name in enumerate(EARLIER):
        starts = {}
        for firmware in ("bios", "uefi"):
            with start(cases, disks[number], f"replaced-{name}-{firmware}", firmware=firmware) as vm:
                starts[firmware] = log_in(cases, vm, password)
        cases.case(f"INS-012/{name}", f"Install onto a disk that held this: {name}. Look for what is left of it, and start the disk on both firmwares.",
                   expected="Only the new table, partitions and file systems are found, and only the new system starts. A part of a storage set is "
                            "refused until --erase-set-member is given.",
                   require={"refusedWithoutTheOption": True, "previewChangedNothing": True, "saysNotErasedForGood": True, "status": 0, "finished": True,
                            "left": [], "signatures": sorted("".join(pair) for pair in SIGNATURES), "old": [],
                            "startFiles": ["./EFI/BOOT/BOOTX64.EFI", "./EFI/ferox/grubx64.efi"], "starts": {"bios": HEALTHY, "uefi": HEALTHY}},
                   observed={**seen[name], "starts": starts},
                   limits=("The earlier systems are made up, but for Ferox: their tables, file systems and labels are real, their programs are not.",))
        disks[number].unlink()
    cases.disks = ""


# --- The first account --------------------------------------------------------------------------

HASHES = ("etc/shadow", "etc/shadow-")  # shadow- is the copy that the account tools keep of the state before


def look_for_secrets(cases, disk, name):
    """Where the hash and the password of the first user are, and what an ordinary user may read of the snapshots."""
    with start(cases, disk, name) as vm:
        here = Machine(cases, vm, cases.password)
        vm.send("read -rs SECRET\r")
        vm.settle(quiet=1)
        vm.send(cases.password + "\r", secret=True)
        vm.expect(ROOT_PROMPT, 60)
        found = here.ask(f"HASH=$(grep ^{USER}: /etc/shadow | cut -d: -f2); mount -o ro,subvolid=5 /dev/vda3 /mnt; [ ${{#HASH}} -gt 20 ] && echo a hash; "
                         "grep -rlF -- \"$HASH\" /mnt /efi 2>/dev/null | sort; echo @@; grep -rlF -- \"$SECRET\" /mnt /efi 2>/dev/null; "
                         "echo @@; stat -c '%a %U:%G' /mnt/@/etc/shadow /mnt/@/etc/shadow- /mnt/@snapshots/installed/etc/shadow; umount /mnt", 300)
        files, words, modes = (part.strip().splitlines() for part in found.split("@@\n"))
        reads = [here.run(f"runuser -u {USER} -- {command}")[0] == 0 for command in (
            "ls /.snapshots", "ls /.snapshots/installed", "cat /.snapshots/installed/etc/shadow", "cat /etc/shadow", "cat /etc/shadow-")]
        account = here.ask(f"passwd -S root; passwd -S {USER}; id -nG {USER}").splitlines()
    allowed = {f"/mnt/{root}/{path}" for root in ("@", "@snapshots/installed") for path in HASHES}
    return {"hash": files[:1] == ["a hash"], "inTheAccounts": "/mnt/@/etc/shadow" in files, "elsewhere": sorted(set(files[1:]) - allowed),
            "password": words, "modes": sorted(set(modes)), "readByTheUser": reads, "root": account[0].split()[1], "user": account[1].split()[1],
            "groups": account[2]}


def account(cases):
    secrets_found = look_for_secrets(cases, cases.base, "account-search")
    word, places = cases.password.encode(), 0
    with cases.base.open("rb") as image:
        rest = b""
        while block := image.read(64 * 1024 ** 2):
            places += word in rest + block
            rest = block[-len(word):]
    cases.case("INS-016/where-the-hash-is", "Search every file of the installed disk for the hash and for the password of the first user, search the whole "
               "disk for the password, and read the snapshot as that user.",
               expected="The hash is only in the account files of the system and of its snapshot, which only root reads. The password is nowhere.",
               require={"hash": True, "inTheAccounts": True, "elsewhere": [], "password": [], "modes": ["600 root:root"], "readByTheUser": [False] * 5,
                        "root": "L", "user": "P", "placesOnTheDisk": 0},
               observed={**secrets_found, "placesOnTheDisk": places})

    disk, new = copy_of(cases, "account"), "other" + secrets.token_hex(6)
    with installed(cases, disk, "account-change") as vm:
        here = Machine(cases, vm, cases.password)
        vm.send(f"chpasswd <<<'{USER}:{new}'\r", secret=True)
        vm.expect(ROOT_PROMPT, 60 * cases.slow)
        preview = here.ask("ferox-restore --snapshot installed")
        status, _ = here.restore("installed")
        here.power_off()
    with start(cases, disk, "account-after") as vm:
        vm.expect(r"ferox login: ", 300 * cases.slow)
        vm.settle(quiet=1)
        vm.send(USER + "\r")
        vm.expect("Password: ", 60 * cases.slow)
        vm.settle()
        vm.send(new + "\r", secret=True)
        refused = vm.expect(rf"Login incorrect|{USER_PROMPT}", 60 * cases.slow)[0] == "Login incorrect"
        health = log_in(cases, vm, cases.password)
    cases.case("INS-016/an-older-password", "Change the password, look at what a restore of the first snapshot would do, restore it, and log in with both.",
               expected="The text says before that the older password is valid again. Then it is, and the newer one is refused.",
               require={"told": True, "status": 0, "newerIsRefused": True, "olderWorks": HEALTHY},
               observed={"told": bool(re.search(rf"an older password is valid: +{USER}", preview)), "status": status, "newerIsRefused": refused, "olderWorks": health})
    disk.unlink()


# --- Keyboard, language and time zone -----------------------------------------------------------------

# Which key of a US keyboard has the place of a German one.
GERMAN = {"y": "z", "z": "y", "-": "/", "/": "&", "_": "?"}


def on_german_keys(text):
    return "".join(GERMAN.get(char, char) for char in text)


def squeezed(text):
    return "\n".join(line.rstrip() for line in text.splitlines() if line.strip())


def screen_shows(here, pattern, timeout):
    """Wait for a text on the first screen, which another console reads from the memory of that screen."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        text = here.ask("tr -d '\\0' </dev/vcs1 | fold -w $(stty -F /dev/tty1 size | cut -d' ' -f2)")
        if re.search(pattern, text):
            return text
        time.sleep(1)
    raise SerialTimeout(f"the screen did not show {pattern!r}: {squeezed(text)}")


def language(cases):
    target = blank(cases.args.out / "language.img")
    password = "zy-/_" + secrets.token_hex(5)
    with cases.boot("language", disks=(target,)) as vm:
        here = Installer(cases, vm)
        refusals = {name: here.run(f"ferox-install --disk /dev/vda --user {USER} {option} --print-plan") for name, option in {
            "keymap": "--keymap german", "locale": "--locale de_XX.UTF-8", "timeZone": "--time-zone Europe/Nowhere"}.items()}
        listed = here.ask("localectl list-keymaps | grep -cx de-latin1; grep -c '^de_DE.UTF-8 ' /usr/share/i18n/SUPPORTED; timedatectl list-timezones | grep -cx Europe/Berlin")
        blocks = target.stat().st_blocks
        # On the computer's own keyboard, whose keys are the German ones only from the password on.
        vm.type_on_keyboard(f"clear; sudo ferox-install --disk /dev/vda --install --user {USER}\n")
        for question, answer in (("Keyboard layout", "de-latin1"), ("Language", "de_DE.UTF-8"), ("Time zone", "Europe/Berlin")):
            screen_shows(here, rf"{question}[^\n]*\(Enter: [^\n]*\):", 60 * cases.slow)
            vm.type_on_keyboard(answer + "\n")
        if cases.args.firmware == "uefi":
            screen_shows(here, r"boot list\?", 60 * cases.slow)
            vm.type_on_keyboard("\n")
        for question in ("Password for tester:", "The same password again:"):
            screen = screen_shows(here, question, 60 * cases.slow)
            time.sleep(0.5)
            vm.type_on_keyboard(on_german_keys(password) + "\n")
        told = "This keyboard now has the layout de-latin1" in screen
        screen_shows(here, "Anything else cancels:", 60 * cases.slow)
        vm.type_on_keyboard(on_german_keys("/dev/vda") + "\n")
        end = screen_shows(here, r"Ferox is installed on|did NOT finish|Cancelled|differ", 600 * cases.slow)
        here.power_off()
    cases.case("INS-017/unknown-names", "Ask for a keyboard, a language and a time zone that do not exist.",
               expected="Each is refused before the first write, with the command that lists what there is, and that command works.",
               require={"refused": {name: [1, True] for name in refusals}, "blocks": 0, "listed": ["1", "1", "1"]},
               observed={"refused": {name: [status, "This lists them: " in output] for name, (status, output) in refusals.items()}, "blocks": blocks,
                         "listed": listed.split(), "said": [output.splitlines()[0] for _, output in refusals.values()]})
    if "Ferox is installed on" not in end:
        raise SerialTimeout(f"the installation on the screen did not finish: {squeezed(end)[-3000:]}")
    with start(cases, target, "language-start") as vm:
        here = Machine(cases, vm, password)
        seen = {"health": here.health, "locale": here.ask("cat /etc/locale.conf"), "console": here.ask("cat /etc/vconsole.conf"),
                "zone": here.ask("date -d 2026-12-24 +%Z; date -d 2026-07-01 +%Z").split(), "day": here.ask("date -d 2026-12-24 +%A"),
                "charset": here.ask("locale charmap"), "record": here.ask("grep -E '^settings.(locale|keymap|time-zone)' /var/lib/ferox/installation").splitlines()}
        # The same keyboard at the login of the installed system.
        screen_shows(here, "ferox login:", 60 * cases.slow)
        vm.type_on_keyboard(USER + "\n")
        screen_shows(here, "Passwor[dt]:", 60 * cases.slow)
        time.sleep(1)
        vm.type_on_keyboard(on_german_keys(password) + "\n")
        time.sleep(3)
        vm.type_on_keyboard(on_german_keys("touch lazy-day") + "\n")
        time.sleep(2)
        seen["typed"] = here.ask(f"ls /home/{USER}")
    cases.case("INS-017/german", "On the keyboard of the machine, choose a German keyboard, German and Berlin's time, and type a password with y, z and signs that "
               "have other places there. Start the disk, and log in over the serial line and on that keyboard.",
               expected="The password is the one that a German keyboard gives, and the three choices are those of the installed system.",
               require={"told": True, "health": HEALTHY, "locale": "LANG=de_DE.UTF-8", "console": "KEYMAP=de-latin1", "zone": ["CET", "CEST"], "day": "Donnerstag",
                        "charset": "UTF-8", "typed": "lazy-day",
                        "record": ["settings.locale=de_DE.UTF-8", "settings.keymap=de-latin1", "settings.time-zone=Europe/Berlin"]},
               observed={**seen, "told": told}, limits=("Programs speak German only where their packages bring a translation.",))
    target.unlink()


# --- The computer's list of boot entries -------------------------------------------------------------------

VARIABLES = "(cd /sys/firmware/efi/efivars && sha256sum *) | awk '{ print $2, $1 }' | sort"
ENTRIES = "efibootmgr | sed -nE 's/^(Boot[0-9A-F]{4}\\*?) +([^\\t]*).*/\\1 \\2/p'"


def boot_entries(cases):
    target = blank(cases.args.out / "entry.img")
    if cases.args.firmware == "bios":
        with cases.boot("entry-bios", disks=(target,)) as vm:
            here = Installer(cases, vm)
            result = here.install("/dev/vda", "--boot-entry", timeout=120)
            here.power_off()
        cases.case("INS-019/bios", "Ask for a boot entry on a computer that has started with BIOS.", expected="It is refused before the first write.",
                   require={"status": 1, "reason": True, "blocks": 0},
                   observed={"status": result["status"], "reason": "BIOS, which has no list of boot entries" in result["output"], "blocks": target.stat().st_blocks})
        target.unlink()
        return
    other, store = blank(cases.args.out / "entry-other.img", 1024 ** 3), cases.args.out / "variables.fd"
    cases.disks = "a blank disk, and a disk that another boot entry points to"
    prepare = ("printf 'label: gpt\\nsize=100MiB, type=uefi\\n' | sfdisk --quiet /dev/vdb && udevadm settle && efibootmgr --quiet --create --disk /dev/vdb --part 1 "
               "--label 'Other System' --loader '\\EFI\\other\\start.efi'")
    with cases.boot("entry", disks=(target, other), variables=store) as vm:
        here = Installer(cases, vm)
        here.ask(prepare)
        first, entries = here.ask(VARIABLES), here.ask(ENTRIES).splitlines()
        plain = here.install("/dev/vda")
        second = here.ask(VARIABLES)
        shown = here.ask("ferox-install --disk /dev/vda --boot-entry", 120)
        asked = here.install("/dev/vda", "--boot-entry")
        third, entries_after = here.ask(VARIABLES), here.ask(ENTRIES).splitlines()
        order = here.ask("efibootmgr | sed -n 's/^BootOrder: //p'").split(",")
        here.power_off()
    new = [line for line in entries_after if line not in entries]
    changed = {line.split("-")[0] for line in set(second.splitlines()) ^ set(third.splitlines())}
    cases.case("INS-019/without-the-choice", "Install on a computer that has another boot entry, and compare all variables of its firmware.",
               expected="They are the same before and after.", require={"status": 0, "variables": True, "otherEntry": True},
               observed={"status": plain["status"], "variables": bool(first) and first == second, "otherEntry": any("Other System" in line for line in entries),
                         "entries": entries, "count": len(first.splitlines())})
    with start(cases, target, "entry-start", variables=store) as vm:
        here = Machine(cases, vm, here.password)
        starts, now = here.health, here.ask("efibootmgr")
        number = new[0][4:8] if new else "none"
        undone = here.ask(f"efibootmgr --quiet --delete-bootnum --bootnum {number}; {ENTRIES}").splitlines()
    cases.case("INS-019/with-the-choice", "Install again with --boot-entry. Start the disk with the same variables, and take the entry away as the text says.",
               expected="The preview shows the list and the change. Exactly one entry is new and the first one, the others stay, and nothing else changes.",
               require={"status": 0, "new": ["Ferox"], "gone": [], "first": True, "changed": ["BootOrder", f"Boot{number}"] if new else [], "shown": True,
                        "undoShown": True, "starts": HEALTHY, "undone": True},
               observed={"status": asked["status"], "new": [line.split(" ", 1)[1] for line in new], "gone": [line for line in entries if line not in entries_after],
                         "first": order[:1] == [number], "changed": sorted(changed, reverse=True) if changed else [],
                         "shown": all(line.strip() in shown for line in entries) and 'An entry "Ferox" would be added and come first' in shown,
                         "undoShown": f"efibootmgr --delete-bootnum --bootnum {number}" in asked["output"], "starts": starts,
                         "undone": not any(line.startswith(f"Boot{number}") for line in undone), "said": asked["output"].splitlines()[-4:], "listAtTheStart": now.splitlines()})
    store.unlink()

    # Variables of the test fill the firmware's store, until it takes no more.
    fill = r"""guid=5b4a7a3c-9d0e-4b52-8f0e-0a51f1a9e001; n=0; for size in 8000 4000 1000 300 100 40; do while true; do n=$((n+1)); { printf '\007\000\000\000'
head -c $size /dev/zero | tr '\0' x; } >/run/fill; cat /run/fill 2>/run/why >/sys/firmware/efi/efivars/FeroxFill$n-$guid || break; [ $n -lt 400 ] || break; done; done; cat /run/why"""
    with cases.boot("entry-refused", disks=(target, other)) as vm:
        here = Installer(cases, vm)
        here.ask(prepare)
        why = here.ask(fill, 300)
        entries, order = here.ask(ENTRIES), here.ask("efibootmgr | grep ^BootOrder")
        refused = here.install("/dev/vda", "--boot-entry")
        same = here.ask(ENTRIES) == entries and here.ask("efibootmgr | grep ^BootOrder") == order
        here.power_off()
    with start(cases, target, "entry-refused-start") as vm:
        starts = log_in(cases, vm, here.password)
    cases.case("INS-019/refused-by-the-firmware", "Fill the firmware's store of variables, and install with --boot-entry.",
               expected="The installation finishes and says that there is no entry. The list is as before, and the disk starts by the default path.",
               require={"status": 0, "finished": True, "told": True, "sameList": True, "starts": HEALTHY, "left": []},
               observed={"status": refused["status"], "finished": bool(re.search(FINISHED, refused["output"])), "left": refused["left"],
                         "told": "The computer did not take the boot entry" in refused["output"], "sameList": same, "starts": starts, "store": why.splitlines()[-1:],
                         "said": refused["output"].splitlines()[-4:]})
    target.unlink()
    other.unlink()
    cases.disks = ""


# --- A shell when the system does not start -----------------------------------------------------------------


def rescue_login(cases, vm, name, password):
    """Answer the two questions of the rescue login on the serial line."""
    vm.expect("User name: ", 60 * cases.slow)
    vm.settle()
    vm.send(name + "\r")
    if password is None:
        return
    vm.expect(r"Password: ", 60 * cases.slow)
    vm.settle()
    vm.send(password + "\r", secret=True)


def rescue(cases):
    disk = copy_of(cases, "rescue")
    with installed(cases, disk, "rescue-break") as vm:
        here = Machine(cases, vm, cases.password)
        ordinary = {"rescueLogins": here.ask("pgrep --count --full rescue-login"), "emergency": here.ask("systemctl is-active emergency.service rescue.service").split(),
                    "shells": here.ask("ps -eo user=,tty=,args= | grep -E ' (tty|ttyS)[0-9]+ +(-|/usr/bin/)?bash' | awk '{ print $1, $2 }' | sort -u").splitlines()}
        # Asked for by its administrator, on a system that works.
        vm.settle()
        vm.send("systemctl --no-block rescue\r")
        vm.expect("User name: ", 120 * cases.slow, consume=False)
        answers = {}
        rescue_login(cases, vm, "", None)
        answers["nothing, the text again"] = vm.expect(rf"You are in rescue mode|{ROOT_PROMPT}", 60 * cases.slow)[0] == "You are in rescue mode"
        for name, password in (("root", None), ("nobody", None), ("no-such", None), (USER, "wrong")):
            rescue_login(cases, vm, name, password)
            answers[f"{name}, {'no password asked' if password is None else 'a wrong password'}"] = vm.expect(
                rf"That did not work|{ROOT_PROMPT}", 60 * cases.slow)[0] == "That did not work"
        rescue_login(cases, vm, USER, cases.password)
        vm.expect(ROOT_PROMPT, 60 * cases.slow)
        rescued, _ = vm.run("test $(id -u) = 0", ROOT_PROMPT, 60 * cases.slow)
        # Without a password in sudo's settings the rescue login still asks for one.
        here.ask("echo 'tester ALL=(ALL:ALL) NOPASSWD: ALL' >/etc/sudoers.d/20-test; chmod 0440 /etc/sudoers.d/20-test")
        here.do("sed -i -E 's|^UUID=[^ ]+( +/home .*)rw,|UUID=00000000-0000-0000-0000-000000000000\\1x-systemd.device-timeout=5,rw,|' /etc/fstab && grep -c 0000-0000 /etc/fstab && sync -f /")
        here.power_off("reboot")
    cases.case("REC-011/ordinary-start", "Look for a shell on a normal start. Then ask for the rescue mode, and answer without a password, as root, as other accounts and with a wrong password.",
               expected="No shell without a login on a normal start, and each of these answers is refused. The first user's password opens a root shell.",
               require={"rescueLogins": "0", "emergency": ["inactive", "inactive"], "refused": {name: True for name in answers}, "rescued": 0, "shells": [f"{USER} ttyS0"]},
               observed={**ordinary, "shells": [line for line in ordinary["shells"] if not line.startswith("root")], "refused": answers, "rescued": rescued})

    with installed(cases, disk, "rescue-broken") as vm:
        text = vm.expect(r"You are in emergency mode[\s\S]*?recovery\.txt", 300 * cases.slow)[0]
        vm.expect("User name: ", 60 * cases.slow)
        vm.settle()
        vm.send(USER + "\r")
        asked = vm.expect(rf"Password: |{ROOT_PROMPT}", 60 * cases.slow)[0] == "Password: "
        vm.settle()
        vm.send("not this one\r")
        refused = vm.expect(rf"That did not work|{ROOT_PROMPT}", 60 * cases.slow)[0] == "That did not work"
        # The computer's own keyboard first, while the serial line waits. Enter alone shows the text again.
        vm.type_on_keyboard("\n")
        time.sleep(1 * cases.slow)
        vm.type_on_keyboard(USER + "\n")
        time.sleep(3 * cases.slow)
        vm.type_on_keyboard(cases.password + "\n")
        time.sleep(3 * cases.slow)
        vm.type_on_keyboard("mount -o remount,rw /\n")
        vm.type_on_keyboard("id -u >/root/from-the-screen\n")
        time.sleep(2 * cases.slow)
        rescue_login(cases, vm, USER, cases.password)
        vm.expect(ROOT_PROMPT, 60 * cases.slow)

        def ask(command):
            return vm.run(command, ROOT_PROMPT, 60 * cases.slow)[1]
        ask("export SYSTEMD_COLORS=0 SYSTEMD_PAGER=")
        shown = ask("tr -d '\\0' </dev/vcs1 | fold -w $(stty -F /dev/tty1 size | cut -d' ' -f2)")
        screen = {"rootShell": ask("cat /root/from-the-screen"), "text": "You are in emergency mode" in shown}
        failed = ask("systemctl list-units --failed --plain --no-legend; systemctl is-active home.mount")
        same = ask("cat /usr/share/ferox/recovery.txt | head -n1")
        ask("rm /etc/sudoers.d/20-test; sed -i -E 's|^UUID=00000000-[^ ]+( +/home .*)x-systemd.device-timeout=5,|UUID='$(findmnt -no UUID /)'\\1|' /etc/fstab; systemctl daemon-reload; sync -f /")
        vm.settle()
        vm.send("exit\r")
        goes_on = vm.expect(r"ferox login: |You are in emergency mode", 180 * cases.slow, consume=False)[0] == "ferox login: "
        health = Machine(cases, vm, cases.password).health
    with start(cases, disk, "rescue-after") as vm:
        after = log_in(cases, vm, cases.password)
    steps = ("Log in below as a person who may use sudo", "press s in the boot menu", "Start the Ferox live medium")
    cases.case("REC-011/broken-fstab", "Name a disk for /home that does not exist, start, and follow the text: once on the machine's keyboard, once over the serial line. "
               "sudo is set to ask for no password.",
               expected="Both show the text with three ways to go on and open a root shell for the first user's password, not without it. After the repair the start goes on.",
               require={"steps": [True] * 3, "passwordAsked": True, "wrongIsRefused": True, "screen": {"rootShell": "0", "text": True}, "goesOn": True, "after": HEALTHY,
                        "text": "FEROX: GO BACK TO A STATE THAT WORKED"},
               observed={"steps": [step in text for step in steps], "passwordAsked": asked, "wrongIsRefused": refused, "screen": screen, "failed": failed.splitlines(),
                         "goesOn": goes_on, "stateAfterGoingOn": health, "after": after, "text": same, "shown": text.splitlines(),
                         "onTheScreen": squeezed(shown).splitlines()[-30:]})
    disk.unlink()


# --- Reading one line after the other --------------------------------------------------------------------------


def plain_terminal(cases):
    """The whole conversation on a line with 80 columns and a terminal type that can do nothing but print."""
    target = blank(cases.args.out / "plain.img")
    with cases.boot("plain", disks=(target,)) as vm:
        here = Installer(cases, vm)
        here.ask("stty cols 80 rows 24; export TERM=dumb")
        vm.settle(quiet=1)
        raw = cases.args.out / "plain/serial.raw"
        begin, before = raw.stat().st_size, len(vm.text())
        vm.send("ferox-install --disk /dev/vda --install\r")
        for question, answer in (("Name of the first user: ", USER), (r"Keyboard layout[^\n]*: ", ""), (r"Language[^\n]*: ", ""), (r"Time zone[^\n]*: ", ""),
                                 *(((r"boot list\?[^\n]*: ", ""),) if cases.args.firmware == "uefi" else ()),
                                 ("Password for tester: ", here.password), ("The same password again: ", here.password), ("Anything else cancels: ", "/dev/vda")):
            vm.expect(question, 60 * cases.slow)
            vm.settle()
            vm.send(answer + "\r", secret=answer == here.password)
        vm.expect(FINISHED, 900 * cases.slow)
        vm.expect(ROOT_PROMPT, 60 * cases.slow)
        shown, bytes_shown = vm.text()[before:], raw.read_bytes()[begin:]
        here.power_off()
    question = shown.index("Anything else cancels: ")
    early = shown[:question]
    bytes_shown = bytes_shown[bytes_shown.index(b"Nothing is written"):bytes_shown.index(b"choose this disk in the computer's own boot menu.")]
    silence = [int(second) for second in re.findall(r"still at work, since (\d+) seconds", shown)]
    cases.case("INS-021/transcript", "Install over a serial line with 80 columns and TERM=dumb, and read what was shown from the top.",
               expected="Before the confirmation it names the disk, what is lost and how to cancel. Nothing but lines of text is sent, no line before the confirmation is "
                        "longer than the terminal, and a long step shows that it goes on.",
               require={"disk": True, "loss": True, "cancel": True, "cancelFirst": True, "controlBytes": [], "longest": True, "finished": True, "steps": True},
               observed={"disk": "This ERASES ALL of /dev/vda" in early, "loss": "Lost: /dev/vda\n  holds nothing that is recognised" in early
                         and early.index("(all of it would be lost)") < early.index("Password for"), "cancel": early.rstrip().endswith("type the full disk path."),
                         "cancelFirst": "Ctrl-C cancels at any time" in early[:early.index("Name of the first user")],
                         "controlBytes": sorted(set(bytes_shown) - set(range(32, 127)) - {10, 13}),
                         "longest": max(map(len, early.splitlines())) <= 80, "finished": True, "steps": all(f"\n==> {step}" in shown for step in STAGES), "stillAtWork": silence,
                         "transcript": shown.splitlines()})
    target.unlink()


# --- The text for the bad day -------------------------------------------------------------------------------------


def checked_text_commands(text):
    commands = commands_in(text)
    if commands != COMMANDS:
        raise SerialTimeout("the recovery guide's command sequence differs from the reviewed commands")
    return dict(zip(COMMANDS, commands))


def run_text_command(vm, line, slow, *, confirm=False, prompt_context=None, **words):
    """Type a reviewed command; answer only an explicitly expected mutation prompt."""
    confirmations = {
        RESTORE: "To restore, type the name of the snapshot.",
        CHOOSE: "To restore, type the name of the snapshot.",
        DELETE: "Deleting cannot be undone. To delete, type the name.",
    }
    question = confirmations.get(line)
    if line not in COMMANDS or confirm != (question is not None) or (confirm and not words.get("NAME")):
        raise SerialTimeout("the recovery command and its confirmation mode do not match")
    for word, value in words.items():
        line = line.replace(word, value)
    vm.settle()
    vm.send(f"{line}; echo \"ended with $?.\"\r")
    end = vm.expect(r"([\s\S]*?)(?:(Anything else cancels: )|^ended with (\d+)\.\n)", 300 * slow)
    said = end[1]
    if end[2]:
        if not confirm or question not in (row.strip() for row in said.splitlines()):
            raise SerialTimeout("unexpected recovery confirmation prompt; no answer sent")
        if prompt_context is not None and not prompt_context(said):
            raise SerialTimeout("recovery confirmation context differs from the fixture; no answer sent")
        vm.settle()
        vm.send(words["NAME"] + "\r")
        end = vm.expect(r"([\s\S]*?)()^ended with (\d+)\.\n", 300 * slow)
        said += end[1]
    elif confirm and end[3] == "0":
        raise SerialTimeout("recovery mutation reported success without a confirmation prompt")
    vm.expect(ROOT_PROMPT, 60 * slow)
    return int(end[3]), said


def text(cases):
    """Work through the recovery text as it is on the medium and on the installed system. Only the words in capitals are filled in."""
    disk, other = copy_of(cases, "text"), cases.other
    other_before = fingerprint(other)

    def need(condition, reason):
        if not condition:
            raise SerialTimeout(f"recovery walkthrough stopped: {reason}")

    def do(vm, line, *, expected=0, **words):
        status, said = run_text_command(vm, line, cases.slow, **words)
        need(status == expected, f"{line!r} ended with status {status}, expected {expected}")
        return status, said

    transitions = []

    def stop_guest(vm, command, reason, timeout):
        # SerialVM uses -no-reboot and reports the QMP SHUTDOWN reason with
        # the QEMU process exit status. Neither alone proves a clean transition.
        vm.settle()
        vm.send(command + "\r")
        status = vm.wait_exit(timeout * cases.slow)
        observed = vm.exit_reason
        need(type(status) is int and status == 0 and observed == reason,
             f"{command!r} ended the guest with status {status}, reason {observed!r}; expected 0 and {reason!r}")
        transitions.append({"command": command, "status": status, "reason": observed})
        return status

    def disk_context(here, *, medium=False):
        # These serial numbers are assigned by SerialVM to the explicitly
        # attached scratch images; do not rely on a device path alone.
        paths = "/dev/vda /dev/vdb" if medium else "/dev/vda"
        status, output = here.run(f"lsblk -dnro NAME,SERIAL {paths}")
        expected = [("vda", "ferox-disk0")] + ([("vdb", "ferox-disk1")] if medium else [])
        need(status == 0 and sorted(tuple(row.split()) for row in output.splitlines()) == expected,
             "the guest disk serials do not match the attached fixture")

    def installed_context(here):
        need(here.health == HEALTHY, "the installed fixture did not reach the expected usable root")
        disk_context(here)
        status, output = here.run("findmnt -nro SOURCE,UUID,FSTYPE,FSROOT /")
        match = re.fullmatch(r"(/dev/vda[1-9][0-9]*)(?:\[/@\])? "
                             r"([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}) btrfs /@", output.strip())
        need(status == 0 and match is not None, "the installed fixture root identity is missing or wrong")
        return match.groups()

    def listing_context(output, *, medium=False):
        rows = [row.strip() for row in output.splitlines()]
        need([row for row in rows if row.startswith("Ferox on ")] == [f"Ferox on {node}, file system {uuid}:"],
             "the listed root partition or filesystem UUID differs from the fixture")
        mode = "This computer runs from another medium." if medium else "In use now: the current system."
        need(mode in rows, "the listed recovery root is not in the expected boot context")
        good = [row for row in rows if re.match(r"good\s", row)]
        match = re.fullmatch(r"good\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+it works", good[0]) if len(good) == 1 else None
        need(match is not None, "the recorded good snapshot is absent, ambiguous or incomplete")
        return match[1] + " it works"

    def preview_context(output):
        rows = [row.strip() for row in output.splitlines()]
        return [row for row in rows if row.startswith("Snapshot:")] == [f"Snapshot:  good, on {node}"]

    def checked_preview(output):
        need(preview_context(output), "the preview does not identify the intended snapshot and root")
        rows = [row.strip() for row in output.splitlines()]
        need("Preview only: nothing was changed. To restore: ferox-restore --snapshot good --restore" in rows,
             "the read-only preview completion is missing")
        taken = [row for row in rows if row.startswith("Taken:")]
        match = re.fullmatch(r"Taken:\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} it works)", taken[0]) if len(taken) == 1 else None
        need(match is not None, "the preview does not identify the recorded snapshot time and reason")
        return match[1]

    def expected_restore_prompt(output):
        return preview_context(output) and [" ".join(row.split()) for row in output.splitlines()
                                            if row.strip().startswith("Taken:")] == [f"Taken: {taken}"]

    def completed_restore(output):
        rows = [row.strip() for row in output.splitlines()]
        matches = [re.fullmatch(r"Restored: good\. The replaced system is (replaced-\d{8}-\d{6}(?:-\d+)?)\.", row)
                   for row in rows]
        names = [match[1] for match in matches if match]
        need(len(names) == 1 and "Restart now: what is written to / before that goes to the replaced system." in rows,
             "restore did not report a complete exchange with a named replaced system")
        return names[0]

    ran = []
    with installed(cases, disk, "text-before") as vm:
        here = Machine(cases, vm, cases.password)
        node, uuid = installed_context(here)
        status, on_disk = here.run(f"cat {TEXT}")
        need(status == 0, "the installed recovery text could not be read successfully")
        lines = checked_text_commands(on_disk)
        ran += [do(vm, lines[TAKE], NAME="good", REASON="it works")[0]]
        status, said = do(vm, lines[LIST])
        taken = listing_context(said)
        ran += [status]
        status, said = do(vm, lines[SHOW], NAME="good")
        need(checked_preview(said) == taken, "the initial snapshot differs from its listing")
        ran += [status]
        here.do("rm /boot/vmlinuz-linux && sync -f /")
        stop_guest(vm, "poweroff", "guest-shutdown", 180)
    with cases.boot("text-medium", disks=(disk, other)) as vm:
        here = Installer(cases, vm)
        status, on_medium = here.run(f"cat {TEXT}")
        need(status == 0, "the live recovery text could not be read successfully")
        status, greeting = here.run("cat /etc/motd.d/*")
        need(status == 0, "the live greeting could not be read successfully")
        lines = checked_text_commands(on_medium)
        head = on_medium.partition("\n1. ")[0]
        need(on_disk == on_medium and TEXT in greeting and max(map(len, on_medium.splitlines())) <= 80
             and "does NOT bring back files in /home" in head and "NOT a backup" in head,
             "the live recovery text differs from the reviewed installed text or lacks its scope")
        disk_context(here, medium=True)
        several, said = do(vm, lines[LIST], expected=1)
        candidate_rows = [row.split() for row in said.splitlines() if row.strip().startswith("/dev/")]
        need("There are several Ferox systems. Choose one with --disk:" in said.splitlines()
             and "ferox-restore: no disk was chosen" in said.splitlines()
             and sorted((row[0], row[-1]) for row in candidate_rows) == [("/dev/vda", "ferox-disk0"), ("/dev/vdb", "ferox-disk1")],
             "the unselected recovery did not refuse with the two expected fixture disks")
        listed, listing = do(vm, lines[DISK_LIST], DISK="/dev/vda")
        need(listing_context(listing, medium=True) == taken, "the live listing identifies a different snapshot")
        ran += [listed]
        previewed, preview = do(vm, lines[DISK_SHOW], DISK="/dev/vda", NAME="good")
        need(checked_preview(preview) == taken, "the selected snapshot differs from the installed preview")
        ran += [previewed]
        status, output = do(vm, lines[CHOOSE], confirm=True, prompt_context=expected_restore_prompt, DISK="/dev/vda", NAME="good")
        ran += [status]
        replaced_name = completed_restore(output)
        stop_guest(vm, "poweroff", "guest-shutdown", 120)
    need(fingerprint(other) == other_before, "the unrelated fixture disk changed during the live restore")
    with installed(cases, disk, "text-after") as vm:
        here = Machine(cases, vm, cases.password)
        healthy = here.health
        need(installed_context(here) == (node, uuid), "the restored fixture is not the recorded installed root")

        def expected_delete_prompt(output):
            rows = [row.strip() for row in output.splitlines()]
            return any(re.fullmatch(rf"{re.escape(replaced_name)}\s+.*\bset aside by a restore(?:, NOT complete)?", row)
                       for row in rows)

        status, deleted = do(vm, lines[DELETE], confirm=True, prompt_context=expected_delete_prompt, NAME=replaced_name)
        need(any(row.strip().startswith(f"Deleted: {replaced_name}. Free space: ") for row in deleted.splitlines()),
             "deletion did not report the intended replaced system")
        ran += [status]
        status, restored = do(vm, lines[RESTORE], confirm=True, prompt_context=expected_restore_prompt, NAME="good")
        completed_restore(restored)
        ran += [status]
        ran += [stop_guest(vm, lines[REBOOT], "guest-reset", 180)]
    with start(cases, disk, "text-last") as vm:
        last = log_in(cases, vm, cases.password)
    head = on_medium.partition("\n1. ")[0]
    cases.case("DOCX-002/commands", "Take a snapshot, delete the kernel, and get the system back from the live medium, with nothing but the commands of the recovery "
               "text, as they are on the medium and on the installed system.",
               expected="Each command works as the text has it. The text is the same in both places, and says first what does not come back and that a snapshot is no backup.",
               require={"commands": list(COMMANDS), "sameText": True, "ran": [0] * 9, "several": [1, True], "healthy": HEALTHY, "last": HEALTHY, "otherDiskUnchanged": True,
                        "first": [True, True], "greeting": True, "columns": True,
                        "transitions": [{"command": "poweroff", "status": 0, "reason": "guest-shutdown"},
                                        {"command": "poweroff", "status": 0, "reason": "guest-shutdown"},
                                        {"command": REBOOT, "status": 0, "reason": "guest-reset"}]},
               observed={"commands": list(commands_in(on_medium)), "sameText": on_disk == on_medium, "ran": ran, "several": [several, "Choose one with --disk" in said],
                         "healthy": healthy, "last": last, "otherDiskUnchanged": fingerprint(other) == other_before,
                         "first": ["does NOT bring back files in /home" in head, "NOT a backup" in head], "greeting": TEXT in greeting,
                         "columns": max(map(len, on_medium.splitlines())) <= 80, "fixtureRoot": {"partition": node, "uuid": uuid},
                         "transitions": transitions},
               limits=("A program typed the commands. Whether a person finds the way with the text alone is for a reviewer to try.",
                       "The reboot status in ran is the observed QEMU process exit status; transitions also record the QMP reason for each stop.",
                       "This command-sequence case does not independently establish the approved target and recovered generation, "
                       "or compare all the unrelated-data sentinel evidence required by the guide."))
    disk.unlink()


# --- The same start for every test --------------------------------------------------------------------------------


def repeat(cases):
    """Run one scenario again, from the same installed disk, after all the others."""
    earlier = {receipt["criterionId"]: receipt for receipt in cases.receipts if receipt["criterionId"].startswith("INS-016/")}
    count = len(cases.receipts)
    account(cases)
    again = cases.receipts[count:]
    del cases.receipts[count:]

    def observed(receipt):
        return json.loads(receipt["observation"]["result"].partition(" Observed: ")[2])
    cases.case("VER-006/same-result", "Run the tests of the account a second time, after all the others that began with the same installed disk. Then compare that disk "
               "with what it was at first.",
               expected="Both runs observed the same, and the disk is unchanged.", require={"cases": 2, "different": [], "disk": True},
               observed={"cases": len(again), "different": [receipt["criterionId"] for receipt in again
                                                             if receipt["criterionId"] not in earlier or observed(receipt) != observed(earlier[receipt["criterionId"]])],
                         "disk": fingerprint(cases.base) == cases.base_was})


def finish(cases):
    cases.base.unlink()
    cases.other.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--contents", type=Path, required=True)
    own, rest = parser.parse_known_args()
    CONTENTS = own.contents
    sys.exit(main(__doc__, __file__, [installation, account, replaced, language, boot_entries, rescue, plain_terminal, text, repeat, finish], rest,
                  always=(installation, finish)))
