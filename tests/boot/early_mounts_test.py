#!/usr/bin/env python3
"""Start the initramfs of an ISO, and follow /proc, /sys, /dev, /run and the console from /init to the login.

QEMU loads the kernel and the initramfs itself, as in live_root_test.py. A fault comes from a second archive behind the
initramfs, which changes one function of /init, or from a stand-in for one program. The ISO is never changed. A disk with a
look-alike root is attached every time and must not change.
"""

import re
import secrets
import shlex
import sys

from guest_cases import main
from live_root_test import DIRECT, NOTHING, OTHER, RECORD, Lab, count, having, record
from serial_vm import LIVE_PROMPT

from ferox_image import initramfs  # live_root_test has made it available

MOUNTS = {"/proc": "proc", "/sys": "sysfs", "/dev": "devtmpfs", "/run": "tmpfs"}
READY = "mounts: /proc proc, /sys sysfs, /dev devtmpfs, /run tmpfs, process 1 is init, the console is ttyS0"
STARTED = "Welcome to"  # systemd's first words
FAULT = (*DIRECT, "A second archive behind the initramfs changed mount_setup() of /init. The ISO was not changed.")
STAND_IN = (*DIRECT, "A stand-in for a program of the initramfs made the fault. The ISO was not changed.")
EARLIER = "/earlier-run"


def archive(files: dict[str, bytes]) -> bytes:
    """A cpio archive in the kernel's newc form. The kernel unpacks it over what came before."""
    data = b""
    for number, (name, content) in enumerate([*files.items(), ("TRAILER!!!", b"")], 1):
        kind = 0o40755 if name.endswith("/") else 0o100755
        name = name.rstrip("/").encode() + b"\0"
        fields = (number, 0 if name.startswith(b"TRAILER") else kind, 0, 0, 1, 0, len(content), 0, 0, 0, 0, len(name), 0)
        data += b"070701" + b"".join(b"%08X" % field for field in fields) + name
        data += b"\0" * (-len(data) % 4) + content
        data += b"\0" * (-len(data) % 4)
    return data


class MountLab(Lab):
    def faulty(self, fault: str, files: dict[str, bytes] | None = None) -> dict:
        """The initramfs of the ISO, whose /init runs `fault` right after it has mounted everything."""
        whole = (self.work / "initramfs-linux.img").read_bytes()
        functions = initramfs.read_archive(whole).members["init_functions"].content.decode()
        head = "\nmount_setup() {"
        if functions.count(head) != 1:
            raise OSError("/init_functions has another form than this test expects")
        functions = functions.replace(head, "\nmount_all() {") + f"{head}\n    mount_all\n    {fault}\n}}\n"
        path = self.work / "initramfs-fault.img"
        path.write_bytes(whole + b"\0" * (-len(whole) % 4) + archive({"init_functions": functions.encode(), **(files or {})}))
        return {"initramfs": path, "iso": self.iso}

    def table(self, vm, ask=None) -> list[list[str]]:
        """Place, type, number and device of each mount."""
        text = (ask or (lambda command: self.early(vm, command)))("cat /proc/self/mountinfo")
        rows = [line.split() for line in text.splitlines() if " - " in line]
        return [[row[4], row[row.index("-") + 1], row[0], row[2]] for row in rows]

    def leave(self, vm) -> None:
        vm.send("exit\r")

    def replace(self, vm, program: str, script: list[str]) -> None:
        self.early(vm, f"mv {program} {program}.real; printf '%s\\n' {' '.join(map(shlex.quote, script))} >{program}; "
                       f"chmod 755 {program}")


def kernel_rows(table: list[list[str]]) -> dict[str, list[str]]:
    """The types at each of the four places. One usable mount is one entry."""
    return {place: [row[1] for row in table if row[0] == place] for place in MOUNTS}


ONCE = {place: [kind] for place, kind in MOUNTS.items()}


def ready_mounts(cases):
    """An intact start, with a look before and after the switch, and the runtime directory of the start after it."""
    with MountLab(cases) as lab:
        marker = secrets.token_hex(8)
        with lab.start("ordinary", "break=postmount", iso=lab.iso) as vm:
            first = lab.shell(vm)
            before = lab.table(vm)
            text = vm.text()
            options = lab.early(vm, "cat /tmp/cmdline").splitlines()
            own = lab.early(vm, "cat /proc/self/comm")
            device = lab.early(vm, "readlink -f /sys/class/block/sr0")
            console = lab.early(vm, "stat -c '%n %F %t:%T' /dev/console /dev/ttyS0; cat /sys/class/tty/console/active").splitlines()
            lab.leave(vm)
            cases.log_in(vm)
            lines = record(cases.ask(vm, f"cat {RECORD}"))
            after = lab.table(vm, lambda command: cases.ask(vm, command))
            consumers = {"/proc": cases.ask(vm, "cat /proc/self/comm"),
                         "/sys": cases.ask(vm, "readlink -f /sys/class/block/sr0"),
                         "/dev": cases.ask(vm, "sudo sh -c 'echo reached >/dev/console' && echo written"),
                         "/run": cases.ask(vm, f"grep -c . {RECORD}; udevadm info /dev/sr0 | grep -c '^E: ID_CDROM='")}
            cases.ask(vm, f"echo {marker} | sudo tee /run/ferox-marker /run/initramfs/ferox-marker >/dev/null")
            read = cases.ask(vm, "cat /run/ferox-marker /run/initramfs/ferox-marker").split()
            kept = record_of(cases.ask(vm, f"cat {RECORD}"))
            boot = cases.ask(vm, "cat /proc/sys/kernel/random/boot_id")
            vm.settle()
            vm.send("sudo poweroff\r")
            vm.wait_exit(120 * cases.slow)
        order = [text.find(part) for part in ("mounts: /proc proc", "running early hook [udev]", " entry: attempt 1")]
        situation = "Start the intact ISO, and look into the initramfs before the switch to the root."

        def case(criterion, expected, require, observed, limits=DIRECT, situation=situation):
            cases.case(criterion, situation, expected=expected, limits=limits, require={**require, "witnessUnchanged": True},
                       observed={**observed, **lab.unchanged()})

        wanted = [option for option in lab.command.split() if "=" in option]
        case("OSB-153/own-process", "The first declared consumer sees its own process data.",
             {"firstLine": READY, "beforeUdevAndTheSearch": True, "missingOptions": [], "ownName": "cat"},
             {"firstLine": first[0], "beforeUdevAndTheSearch": -1 < order[0] < order[1] < order[2], "ownName": own,
              "missingOptions": [option for option in wanted if option not in options], "options": len(options)})
        case("OSB-154/fixture-bus", "The declared discovery consumer can resolve the fixture bus.",
             {"firstLine": READY, "onAController": True, "selected": True},
             {"firstLine": first[0], "device": device, "onAController": bool(re.match(r"/sys/devices/pci0000:00/.+/block/sr0$", device)),
              "selected": count(first, "medium: opened /dev/sr0, the same as selected") == 1})
        case("OSB-155/console-reached", "The initial program reaches the configured endpoint.",
             {"nodes": ["/dev/console character special file 5:1", "/dev/ttyS0 character special file 4:40"],
              "kernelConsole": "ttyS0", "initSpoke": True, "shellAnswered": True},
             {"nodes": console[:2], "kernelConsole": console[-1].split()[-1],
              "initSpoke": ":: running early hook [ferox-live]" in text, "shellAnswered": True, "firstLine": first[0]},
             (*DIRECT, "initSpoke is text of /init that arrived on the first serial port. shellAnswered is a fresh question that the "
                       "shell on /dev/console answered there."))

        with lab.start("next", iso=lab.iso) as vm:
            cases.log_in(vm)
            again = {"boot": cases.ask(vm, "cat /proc/sys/kernel/random/boot_id"),
                     # Not in the log, which has this very command.
                     "found": cases.ask(vm, f"sudo grep -rls --exclude-dir=log {marker} /run; ls /run/ferox-marker "
                                            "/run/initramfs/ferox-marker 2>/dev/null").split(),
                     "firstLine": record(cases.ask(vm, f"cat {RECORD}"))[0]}
        case("OSB-156/one-boot-only", "The marker is readable for that boot only.",
             {"readBack": [marker, marker], "nextStart": [], "otherBoot": True, "firstLine": READY},
             {"readBack": read, "nextStart": again["found"], "otherBoot": again["boot"] != boot, "firstLine": again["firstLine"]},
             situation="Write a marker into /run of the running system, read it back, power off and start again.")

        numbers = {place: [row[2] for row in table if row[0] == place] for table in (before,) for place in MOUNTS}
        case("OSB-157/same-mounts", "Each required consumer retains one usable mount.",
             {"before": ONCE, "after": ONCE, "sameMounts": True, "said": "mounts: the same after the switch",
              "consumers": {"/proc": "cat", "/sys": device, "/dev": "reached\nwritten", "/run": f"{len(lines)}\n1"}},
             {"before": kernel_rows(before), "after": kernel_rows(after), "numbers": numbers, "consumers": consumers,
              "sameMounts": numbers == {place: [row[2] for row in after if row[0] == place] for place in MOUNTS},
              "said": having(lines, "mounts: the same"), "atTheSwitch": having(lines, "mounts: at the switch")},
             situation="Compare the mounts in the initramfs, just before the switch, with those of the running system.")

        # The runtime directory of the start above, as a fault would leave it to the next one.
        files = {f"{EARLIER[1:]}/": b"", f"{EARLIER[1:]}/initramfs/": b"",
                 f"{EARLIER[1:]}/initramfs/live-root": kept.encode()}
        for name, more, says in (
                ("earlier-marker", {f"{EARLIER[1:]}/ferox-marker": marker.encode()}, "/run/ferox-marker"),
                ("earlier-record", {}, f"{RECORD} of another start")):
            with lab.start(name, **lab.faulty(f"cp -a {EARLIER}/. /run/", files | more)) as vm:
                seen = lab.stopped(vm)
            own = seen["record"][len(record(kept)):]  # the lines before are of the start before
            seen |= {"record": own, "handovers": count(own, "handover")}
            case(f"OSB-156/{name}", "Detect nonvolatile state before accepting a clean session.",
                 {"stop": "mounts: earlier-state", "entries": 0, **NOTHING,
                  "reason": f"STOP at mounts: earlier-state: /run has to be empty at a start, and it has {says}"},
                 {**seen, "entries": count(own, "entry"), "reason": having(own, "STOP")}, FAULT,
                 "Give a start the runtime directory of the start before it" + (", with its marker." if more else "."))


def record_of(text: str) -> str:
    return "".join(f"{line}\n" for line in text.splitlines() if line.startswith("live-root "))


def missing_mounts(cases):
    """One of the four is not there. The first check says so; leaving the shell mounts it once and goes on."""
    with MountLab(cases) as lab:
        def absent(name, criterion, fault, stop, says, expected, situation, also=None, more=None):
            with lab.start(name, "break=medium", **lab.faulty(fault)) as vm:
                seen = lab.stopped(vm)
                seen |= {"entries": count(seen["record"], "entry"), "udevRunning": "running early hook [udev]" in vm.text(),
                         "console": f"{stop}: " in vm.text(), "started": STARTED in vm.text()}
                if also:
                    seen |= also(vm)
            seen |= {**lab.unchanged(), "reason": having(seen["record"], "STOP")}
            cases.case(criterion, situation, expected=expected, limits=FAULT,
                       require={"stop": stop, "reason": f"STOP at {stop}: {says}", "entries": 0, "udevRunning": False, "console": True,
                                "started": False, **NOTHING, **(more or {})}, observed=seen)

        def go_on(vm):
            """Leave the shell. The start mounts what is missing, checks again, and comes to the next stop that was asked for."""
            lab.leave(vm)
            lines = lab.shell(vm)
            return {"afterExit": [line for line in lines if line.startswith("mounts: ")], "mountsAfterExit": kernel_rows(lab.table(vm)),
                    "selected": count(lines, "medium: sr0 is the only candidate")}

        repaired = {"afterExit": [READY], "mountsAfterExit": ONCE, "selected": 1}
        absent("no-proc", "OSB-153/no-process-mount", "umount /proc", "mounts: missing-mount",
               "nothing is mounted at /proc, and /init reads the kernel's command line there",
               "Report the missing dependency at the expected stage.",
               "Take /proc away right after /init has mounted it. Then leave the shell.", go_on, repaired)
        absent("no-sys", "OSB-154/no-topology-mount",
               "umount /sys/firmware/efi/efivars 2>/dev/null; umount /sys", "mounts: missing-mount",
               "nothing is mounted at /sys, and udev and the search for the medium find the devices there",
               "Classify missing infrastructure rather than absent media.",
               "Take /sys away right after /init has mounted it, with the medium in its drive. Then leave the shell.", go_on, repaired)

        def answers(vm):
            """The nodes are gone, and the shell still answers, on a new /dev/console."""
            return {"nodes": lab.early(vm, "ls /dev/ttyS0 /dev/console 2>/dev/null").split()}

        for name, gone in (("no-serial-node", "ttyS0"), ("no-console-node", "console")):
            absent(name, f"OSB-155/{name}", f"rm /dev/{gone}", "mounts: missing-console",
                   f"the kernel's console is {gone}, and /dev has no such device",
                   "Record a device setup error rather than a successful silent boot.",
                   f"Take /dev/{gone} away right after /init has mounted /dev.", answers,
                   {"nodes": ["/dev/console"] if gone == "ttyS0" else ["/dev/console", "/dev/ttyS0"]})

        with lab.start("no-sys-later", "break=medium", iso=lab.iso) as vm:
            lab.shell(vm)
            lab.early(vm, "umount -l /sys")
            lab.leave(vm)
            seen = lab.stopped(vm)
        cases.case("OSB-154/lost-topology", "Take /sys away after the medium was selected and before it is opened.",
                   expected="Classify missing infrastructure rather than absent media.",
                   require={"stop": "medium: missing-topology", **NOTHING}, observed={**seen, **lab.unchanged()}, limits=DIRECT)


def lost_at_the_switch(cases):
    """The program that switches to the root forgets one mount."""
    with MountLab(cases) as lab:
        for place, says in (
                ("/sys", "mounts: lost at the switch: systemd mounted /sys again, before any service"),
                ("/run", "STOP at started: lost-record: /run is not the one of the initramfs. This service is the first that needs it")):
            with lab.start(f"lost{place.replace('/', '-')}", "break=postmount", iso=lab.iso) as vm:
                lab.shell(vm)
                before = lab.table(vm)
                lab.replace(vm, "/usr/bin/switch_root", ["#!/usr/bin/ash", f"umount -l {place}", 'exec /usr/bin/switch_root.real "$@"'])
                lab.leave(vm)
                cases.log_in(vm)
                after = lab.table(vm, lambda command: cases.ask(vm, command))
                told = [line for line in record(vm.text()) if "lost at the switch" in line or line.startswith("STOP at started")]
                unit = cases.ask(vm, "systemctl show -P ActiveState ferox-live-started.service")
            # A number can be used again, but a mount of the initramfs is always listed before the root.
            root = [row[0] for row in after].index("/")
            kept = [row[0] for row in after[:root] if row[0] in MOUNTS and row in before]
            cases.case(f"OSB-157/lost{place.replace('/', '-')}", f"Let the switch to the root drop {place}.",
                       expected="Identify the first affected final-root action.", limits=STAND_IN,
                       require={"told": [says], "otherMount": [place], "after": ONCE, "witnessUnchanged": True,
                                "service": "failed" if place == "/run" else "active"},
                       observed={"told": told, "after": kernel_rows(after), "service": unit, **lab.unchanged(),
                                 "otherMount": [name for name in MOUNTS if name not in kept]})


def repeated_setup(cases):
    """The hook's own function that mounts what is missing, called again and against a foreign mount."""
    with MountLab(cases) as lab:
        call = "( . /hooks/ferox-live; mount_missing )"
        with lab.start("twice", "break=medium", iso=lab.iso) as vm:
            lab.shell(vm)
            tables = [lab.table(vm)]
            for _ in range(2):
                said = lab.early(vm, f". /init_functions; {call}")
                tables.append(lab.table(vm))
        cases.case("OSB-158/twice", "Call the function that mounts what is missing two more times in an intact start.",
                   expected="Each virtual target retains exactly one expected mount.",
                   require={"mounts": [ONCE] * 3, "difference": [], "witnessUnchanged": True},
                   observed={"mounts": [kernel_rows(table) for table in tables], "said": said, **lab.unchanged(),
                             "difference": [row for table in tables[1:] for row in table if row not in tables[0]]
                             + [row for table in tables[1:] for row in tables[0] if row not in table]}, limits=DIRECT)

        for name, fault, kinds in (
                ("foreign", "umount /sys/firmware/efi/efivars 2>/dev/null; umount /sys; mount -t tmpfs foreign /sys", ["tmpfs"]),
                ("covered", "mount -t tmpfs foreign /sys", ["sysfs", "tmpfs"])):
            with lab.start(f"conflict-{name}", **lab.faulty(f"{fault}; echo kept >/sys/ferox-marker")) as vm:
                seen = lab.stopped(vm)
                tables = [lab.table(vm)]
                lab.leave(vm)
                again = lab.stopped(vm)
                tables.append(lab.table(vm))
                marker = lab.early(vm, "cat /sys/ferox-marker")
            cases.case(f"OSB-158/conflict-{name}", "Mount a memory file system with a marker " +
                       ("in place of" if name == "foreign" else "over") + " sysfs at /sys. Leave the shell once, so that the setup runs again.",
                       expected="Report a conflict without covering the existing source.", limits=FAULT,
                       require={"stop": "mounts: conflicting-mount", "reasons": [
                                    f"STOP at mounts: conflicting-mount: /sys has to have sysfs once, and has: {' '.join(kinds)}. "
                                    "It was left as it is"] * 2,
                                "sys": [kinds, kinds], "sameMounts": True, "marker": "kept", "entries": 0, **NOTHING},
                       observed={**again, "firstStop": seen["stop"], "sys": [kernel_rows(table)["/sys"] for table in tables],
                                 "reasons": [line for line in again["record"] if line.startswith("STOP")], "marker": marker,
                                 "sameMounts": tables[0] == tables[1], "entries": count(again["record"], "entry"), **lab.unchanged()})


HELD = "ls -l /proc/1/fd | sed -n 's/.* -> //p'; losetup --list --noheadings --output NAME,BACK-FILE"


def boundary(lab, vm) -> dict:
    """What the initramfs holds beside the kernel's own file systems."""
    return {"mounts": [row[0] for row in lab.table(vm) if row[0] not in ("/", *MOUNTS, "/sys/firmware/efi/efivars")],
            "held": [line for line in lab.early(vm, HELD).splitlines() if re.search(r"/dev/(loop|sr|sd|vd)|/run/archiso|/sysroot", line)]}


def released_resources(cases):
    """Stop at each stage that holds something, and count what is left. Then let one release fail."""
    complete = "cleanup: complete, no mount and no loop device of the search is left"
    with MountLab(cases) as lab:
        def altered(stream):
            place = lab.files["/ferox/x86_64/airootfs.sha512"]["start"]
            stream.seek(place)
            digit = stream.read(1)
            stream.seek(place)
            stream.write(b"0" if digit != b"0" else b"1")

        ledger = {}
        with lab.copy(altered) as damaged:
            for stage, append, options in (
                    ("options", f"archisosearchuuid={OTHER}", {"iso": lab.iso}), ("medium", "", {}),
                    ("contents", "copytoram=y", {"iso": damaged}), ("root", "cow_spacesize=none", {"iso": lab.iso}),
                    ("init", "init=/usr/bin/ferox-absent copytoram=y", {"iso": lab.iso})):
                with lab.start(f"release-{stage}", append, **options) as vm:
                    seen = lab.stopped(vm)
                    ledger[stage] = {"stop": seen["stop"], "cleanup": having(seen["record"], "cleanup"), **boundary(lab, vm)}
        clean = {"cleanup": complete, "mounts": [], "held": []}
        cases.case("OSB-152/stop-paths", "Stop the search at five stages: options, medium, contents, root and init. Look each time at the "
                   "mounts, the loop devices and the open files of process 1.",
                   expected="Temporary descriptors and mounts return to the reviewed boundary.",
                   require={"options": {"stop": "options: conflicting-selectors", **clean}, "medium": {"stop": "medium: no-medium", **clean},
                            "contents": {"stop": "contents: wrong-payload", **clean}, "root": {"stop": "root: no-memory-layer", **clean},
                            "init": {"stop": "init: missing-init", **clean}, "witnessUnchanged": True},
                   observed={**ledger, **lab.unchanged()},
                   limits=(*DIRECT, "The digest on a disposable copy was changed for the stage contents."))

        with lab.start("release-fails", "break=medium init=/usr/bin/ferox-absent", iso=lab.iso) as vm:
            lab.shell(vm)
            lab.replace(vm, "/usr/bin/umount", ["#!/usr/bin/ash", '[ "$1" != /run/archiso/cowspace ] || exit 32',
                                                'exec /usr/bin/umount.real "$@"'])
            lab.leave(vm)
            seen = lab.stopped(vm)
            left = boundary(lab, vm)
        shown = [line for line in seen["record"] if line.startswith(("STOP", "cleanup"))]
        reason = "STOP at init: missing-init: the root has no /usr/bin/ferox-absent that can be started"
        cases.case("OSB-152/release-fails", "Stop at the first program, and let the release of the memory file system fail.",
                   expected="Report cleanup incomplete independently of the original boot error.",
                   require={"stop": "init: missing-init", "shown": [reason, "cleanup: incomplete, these are left: /run/archiso/cowspace"],
                            "mounts": ["/run/archiso/cowspace"], "held": [], "handovers": 0, "witnessUnchanged": True},
                   observed={**seen, "shown": shown, **left, **lab.unchanged()}, limits=STAND_IN)


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [ready_mounts, missing_mounts, lost_at_the_switch, repeated_setup, released_resources]))
