#!/usr/bin/env python3
"""Check what a live session writes, where, and that nothing of it is left at the next start.

Three starts of one ISO: the first ends in order, the second loses its power, the third looks for leftovers.
A disk with an existing home is attached to all of them. It must stay unused and byte-identical.
"""

from pathlib import Path
import re
import secrets
import subprocess
import sys

from guest_cases import main
from serial_vm import SerialClosed, sha256

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "image"))

from ferox_image import live_state  # noqa: E402
from ferox_image.lock import decode as decode_lock  # noqa: E402

POLICY = live_state.decode((ROOT / "image/live-state.json").read_bytes())
PACKAGES = sum(package.target == "image" for package in decode_lock((ROOT / "image/inputs.lock.json").read_bytes()).packages)
LOWER = "/run/archiso/airootfs"
UPPER = "/run/archiso/cowspace/persistent_/x86_64/upperdir"
BASE = "/run/archiso/bootmnt/ferox/x86_64/airootfs.sfs"
PLACES = ("/home/live", "/etc", "/tmp", "/var/tmp", "/var/lib", "/run", "/root")
MIB = 1024 ** 2


def make_home_disk(path):
    """A whole-disk file system that looks like somebody's home volume."""
    tree = path.with_suffix(".d")
    (tree / "live").mkdir(parents=True, exist_ok=True)
    (tree / "live/.bashrc").write_text("echo FOREIGN-HOME\n")
    path.unlink(missing_ok=True)
    subprocess.run(["mkfs.ext4", "-q", "-L", "home", "-d", tree, path, "64M"], check=True)
    return sha256(path)


def written(cases, vm):
    """Every file and link that this session has put over the image, by its path in the guest."""
    output = cases.ask(vm, f"sudo find {UPPER} ! -type d -printf '/%P\\n'", 120)
    return [line for line in output.splitlines() if line.startswith("/")]


def identity(cases, vm):
    return cases.ask(vm, "cat /etc/machine-id"), cases.ask(vm, "cat /proc/sys/kernel/random/boot_id")


def plant(cases, vm, marker):
    cases.ask(vm, f"for d in {' '.join(PLACES)}; do sudo touch $d/{marker}; done; logger -t ferox-test {marker}")
    return leftovers(cases, vm, marker)


def leftovers(cases, vm, marker):
    """In how many places a marker is, and how often the log has it."""
    files = cases.ask(vm, f"for d in {' '.join(PLACES)}; do sudo test -e $d/{marker} && echo $d; done")
    logged = cases.ask(vm, f"sudo journalctl -q -t ferox-test --no-pager | grep -c {marker}")
    return {"places": files.split(), "logged": int(logged)}


def first_session(cases, vm):
    unmapped = [str(problem) for problem in
                live_state.check_writers(POLICY, {path: "guest" for path in written(cases, vm)})]
    cases.case("OSB-159/written-paths", "List every file that the start wrote over the image, and look up its place.",
               expected="Each path has a named owner and retention class.",
               require={"withoutPlace": []},
               observed={"withoutPlace": unmapped, "files": len(written(cases, vm)),
                         "places": sorted({POLICY.place(path) or "none" for path in written(cases, vm)}),
                         "history": cases.ask(vm, "echo $HISTFILE")},
               limits=("Files in the memory layer over the image. New directories, and files in /run and /tmp, which are "
                       "file systems of their own, are not in the list.",))

    lower = cases.ask(vm, f"sha256sum <{LOWER}/home/live/.bashrc")
    cases.ask(vm, "echo first >~/note && echo second >>~/note && echo '# mine' >>~/.bashrc")
    cases.case("OSB-161/home-changes", "Create and edit a file in the home, and change one from the image.",
               expected="The active session sees the edit without changing the base.",
               require={"note": ["first", "second"], "ownChange": "# mine", "imageCopy": "unchanged",
                        "layer": ["/home/live/.bashrc", "/home/live/note"]},
               observed={"note": cases.ask(vm, "cat ~/note").splitlines(), "ownChange": cases.ask(vm, "tail -n1 ~/.bashrc"),
                         "imageCopy": "unchanged" if cases.ask(vm, f"sha256sum <{LOWER}/home/live/.bashrc") == lower
                         else "changed",
                         "layer": [path for path in sorted(written(cases, vm))
                                   if path in ("/home/live/note", "/home/live/.bashrc")]})
    cases.home_disk = {"label": cases.ask(vm, "lsblk -dno LABEL /dev/vda"),
                       "mounted": cases.ask(vm, "lsblk -no MOUNTPOINTS /dev/vda"),
                       "foreignShellFile": int(cases.ask(vm, "grep -c FOREIGN-HOME ~/.bashrc"))}

    before = [path for path in written(cases, vm) if "pacman" in path]
    count = int(cases.ask(vm, "pacman -Q 2>/dev/null | wc -l"))
    cases.case("OSB-163/offline-inventory", "Read the package inventory as the live user.",
               expected="The inventory remains available without durable writes.",
               require={"packages": PACKAGES, "newFiles": []},
               observed={"packages": count, "about": cases.ask(vm, "pacman -Qo /usr/bin/bash"),
                         "newFiles": sorted(set(path for path in written(cases, vm) if "pacman" in path) - set(before))})
    status, output = cases.run(vm, "sudo pacman -Sw --noconfirm less")
    cases.case("OSB-163/unavailable-cache", "Ask for a package that is not in the cache, without a network.",
               expected="Report the unavailable operation without populating a neighboring volume.",
               require={"refused": True, "cached": [], "homeDiskMounted": ""},
               observed={"refused": status != 0, "message": output.splitlines()[-1],
                         "cached": cases.ask(vm, "ls -A /var/cache/pacman/pkg").split(),
                         "homeDiskMounted": cases.ask(vm, "lsblk -no MOUNTPOINTS /dev/vda")},
               limits=("The disk's digest after all three starts is in OSB-161/unrelated-home.",))

    # Large messages, so that journald's limit on their number per half minute is not what ends them.
    first = f"first-{secrets.token_hex(4)}"
    last = f"last-{secrets.token_hex(4)}"
    usage = "sudo du -s -B1 /run/log/journal | cut -f1"
    small = int(cases.ask(vm, f"logger -t ferox-flood {first}; {usage}"))
    has = "sudo journalctl -q -b -t ferox-flood --no-pager | grep -c "
    cases.case("OSB-162/ordinary-log", "Write a few log messages.",
               expected="Logs stay in the approved volatile location with the configured limit.",
               require={"kept": 1, "withinLimit": True, "fileSystem": "tmpfs", "onDisk": "nothing"},
               observed={"kept": int(cases.ask(vm, has + first)), "withinLimit": small <= POLICY.log_limit_bytes,
                         "bytes": small, "limit": POLICY.log_limit_bytes,
                         "fileSystem": cases.ask(vm, "findmnt -no FSTYPE -T /run/log/journal"),
                         "onDisk": cases.ask(vm, "sudo find /var/log/journal -type f | grep . || echo nothing")})
    # Random, because journald compresses.
    cases.ask(vm, "head -c 36000000 /dev/urandom | base64 -w 6000 | systemd-cat -t ferox-flood; "
                  "sudo journalctl --sync", 300)
    cases.ask(vm, f"sleep 1; logger -t ferox-flood {last}; sudo journalctl --sync")
    full = int(cases.ask(vm, usage))
    oldest, newest = int(cases.ask(vm, has + first)), int(cases.ask(vm, has + last))
    cases.case("OSB-162/log-over-its-limit", "Send 48 MB of messages, more than the limit.",
               expected="Report a bounded retention event without redirecting to a disk.",
               require={"oldestKept": 0, "newestKept": 1, "withinLimit": True, "onDisk": "nothing", "homeDiskMounted": ""},
               observed={"oldestKept": oldest, "newestKept": newest,
                         "withinLimit": full <= POLICY.log_limit_bytes, "bytes": full, "limit": POLICY.log_limit_bytes,
                         "event": "the oldest messages were dropped" if newest > oldest else "nothing was dropped",
                         "onDisk": cases.ask(vm, "sudo find /var/log/journal -type f | grep . || echo nothing"),
                         "homeDiskMounted": cases.ask(vm, "lsblk -no MOUNTPOINTS /dev/vda")})


def three_sessions(cases):
    disk = cases.args.out / "home.img"
    disk_sha256 = make_home_disk(disk)
    cases.sessions, bases, planted, found = [], [], [], []
    try:
        for name in ("first", "after-orderly-end", "after-power-cut"):
            with cases.boot(name, disks=(disk,)) as vm:
                cases.log_in(vm)
                cases.sessions.append(identity(cases, vm))
                bases.append(cases.ask(vm, f"sha256sum <{BASE}", 120).split()[0])
                if planted:
                    found.append(leftovers(cases, vm, planted[-1]))
                if name == "first":
                    first_session(cases, vm)
                if name != "after-power-cut":
                    planted.append(f"ferox-marker-{secrets.token_hex(4)}")
                    state = plant(cases, vm, planted[-1])
                    if state != {"places": list(PLACES), "logged": 1}:
                        raise OSError(f"the marker was not planted: {state}")
                if name == "after-orderly-end":
                    vm.cut_power()
                else:
                    vm.settle()
                    vm.send("sudo poweroff\r")
                    vm.wait_exit(120 * cases.slow)
    except SerialClosed as error:
        raise OSError(f"the guest ended too early: {error}") from error
    after = sha256(disk)
    disk.unlink()

    nothing = {"places": [], "logged": 0}
    same = {"baseImages": 1, "isoUnchanged": True}
    base = {"baseImages": len(set(bases)), "isoUnchanged": sha256(cases.args.iso) == cases.iso_sha256}
    machines, boots = zip(*cases.sessions)
    form = [bool(re.fullmatch(r"[0-9a-f]{32}", machine)) for machine in machines]
    cases.case("OSB-160/three-sessions", "Compare the machine and boot IDs of three starts. The values are not recorded.",
               expected="Each has an independently generated session identity.",
               require={"wellFormed": [True] * 3, "differentMachineIds": 3, "differentBootIds": 3},
               observed={"wellFormed": form, "differentMachineIds": len(set(machines)), "differentBootIds": len(set(boots))})
    cases.case("OSB-161/unrelated-home", "Attach a disk with a file system named home during all three starts.",
               expected="Prove it is neither selected nor modified implicitly.",
               require={"label": "home", "mounted": "", "foreignShellFile": 0, "unchanged": True},
               observed={**cases.home_disk, "unchanged": after == disk_sha256, "sha256": after})
    cases.case("OSB-164/after-orderly-end", "Leave a marker in each writable place and in the log, power off, and start again.",
               expected="No prior transient markers survive.", require={**nothing, **same}, observed={**found[0], **base})
    cases.case("OSB-164/after-power-cut", "Do the same, but cut the power.",
               expected="The base remains identical and stale runtime markers remain absent.",
               require={**nothing, **same}, observed={**found[1], **base, "baseSha256": bases[-1]})


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [three_sessions]))
