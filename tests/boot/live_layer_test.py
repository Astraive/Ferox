#!/usr/bin/env python3
"""Check that everything a live session changes stays in its own memory layer, also with two sessions on one ISO at a time.

Four starts of one ISO: two run beside each other, one follows the ordinary end of the first, and one a power cut. Each machine has
a small disk of its own, which nothing may write to. The ISO and the disks are compared byte by byte at the end.
"""

import re
import secrets
import sys

from guest_cases import main
from live_state_test import BASE, LOWER, MIB, PLACES, UPPER, identity, leftovers, plant
from serial_vm import SerialClosed, sha256

from ferox_image import live_state  # live_state_test has made it available

HOME, SAMPLE = "/home/live/.bashrc", "/etc/issue"
LAYER = "/run/archiso/cowspace"
MADE_UP = "The report was made from the guest's by changing it on the machine that runs the test."


def digest(cases, vm, path):
    return cases.ask(vm, f"sudo sha256sum {path}", 180).split()[0]


def used(cases, vm):
    """Bytes in the memory layer, and what it has room for."""
    return [int(number) for number in cases.ask(vm, f"df -B1 --output=used,size {LAYER} | tail -n 1").split()]


def layers(cases, vm):
    marker = f"/srv/ferox-{secrets.token_hex(4)}"
    cases.ask(vm, f"echo here | sudo tee {marker} >/dev/null")
    report = cases.ask(vm, "cat /proc/mounts")
    parts, found = live_state.check_layers(report)
    status, refused = cases.run(vm, f"sudo touch {LOWER}/ferox-marker")
    cases.case("OSB-297/two-layers", "Read the guest's mounts, make one small file, and look for it in both layers.",
               expected="The marker is visible through the volatile layer only.",
               require={"problems": [], "base": ["squashfs", False], "changes": ["tmpfs", True], "inTheView": "here", "inTheChanges": "here",
                        "inTheBase": "no", "baseRefusesWrites": True},
               observed={"problems": [str(problem) for problem in found], "layers": parts,
                         **{part: [parts[part]["type"], parts[part]["writable"]] for part in parts}, "inTheView": cases.ask(vm, f"cat {marker}"),
                         "inTheChanges": cases.ask(vm, f"sudo cat {UPPER}{marker}"),
                         "inTheBase": cases.ask(vm, f"test -e {LOWER}{marker} && echo yes || echo no"),
                         "baseRefusesWrites": status != 0 and "Read-only file system" in refused})
    mocks = {"the base takes the changes": report.replace(f"upperdir={UPPER}", f"upperdir={LOWER}/upperdir"),
             "the base is writable": re.sub(rf"({LOWER} squashfs )ro", r"\1rw", report)}
    cases.case("OSB-297/mock-report", "Change the report, so that the base is the writable layer, and then so that the base can be written.",
               expected="Reject the ambiguous isolation proof.",
               require={"changed": [True, True], "refused": [["wrong-layer"], ["wrong-layer"]]},
               observed={"changed": [mock != report for mock in mocks.values()],
                         "refused": [[problem.code for problem in live_state.check_layers(mock)[1]] for mock in mocks.values()],
                         "messages": {name: [str(problem) for problem in live_state.check_layers(mock)[1]] for name, mock in mocks.items()}},
               limits=(MADE_UP,))


def changes(cases, vm, original):
    """Edit one file and remove another. Both are from the image."""
    cases.ask(vm, f"echo '# mine' >>{HOME}")
    edited = {"view": digest(cases, vm, HOME) != original["home"], "lastLine": cases.ask(vm, f"tail -n 1 {HOME}"),
              "base": digest(cases, vm, f"{LOWER}{HOME}") == original["home"], "layer": cases.ask(vm, f"sudo test -f {UPPER}{HOME} && echo yes")}
    cases.ask(vm, f"sudo rm {SAMPLE}")
    removed = {"view": cases.ask(vm, f"test -e {SAMPLE} && echo there || echo gone"),
               "base": digest(cases, vm, f"{LOWER}{SAMPLE}") == original["sample"],
               # How the layer says "removed": a character device with the numbers 0 and 0.
               "layer": cases.ask(vm, f"sudo stat -c '%F %t:%T' {UPPER}{SAMPLE}")}
    return edited, removed


def capacity(cases, vm):
    path = f"/srv/ferox-{secrets.token_hex(4)}"
    before, size = used(cases, vm)
    cases.ask(vm, f"sudo dd if=/dev/urandom of={path} bs=1M count=16 status=none", 120)
    small, _ = used(cases, vm)
    base = digest(cases, vm, BASE)
    status, output = cases.run(vm, f"sudo dd if=/dev/zero of={path}.full bs=1M", 300)
    full, _ = used(cases, vm)
    error = f"dd: error writing '{path}.full': No space left on device"
    refused = {"status": status, "message": output.splitlines()[0] if output else "", "baseUnchanged": digest(cases, vm, BASE) == base,
               "diskMounted": cases.ask(vm, "lsblk -no MOUNTPOINTS /dev/vda"), "stillAnswers": cases.ask(vm, "echo $((3 * 5))")}
    cases.ask(vm, f"sudo rm {path} {path}.full")
    after, _ = used(cases, vm)
    return ({"limit": size, "written": 16 * MIB, "accounted": 16 * MIB <= small - before < 17 * MIB, "bytes": small - before},
            {**refused, "error": error, "full": full == size, "limit": size, "givenBack": after - before < MIB})


def off(cases, vm):
    vm.settle()
    vm.send("sudo poweroff\r")
    vm.wait_exit(120 * cases.slow)


def sessions(cases):
    disks = {}
    for name in ("first", "second"):
        disks[name] = cases.args.out / f"{name}.img"
        disks[name].write_bytes(secrets.token_bytes(4 * MIB))
    before = {name: sha256(path) for name, path in disks.items()}
    ids, bases = {}, {}

    def enter(name, vm):
        cases.log_in(vm)
        ids[name], bases[name] = identity(cases, vm), digest(cases, vm, BASE)
        return {"home": digest(cases, vm, HOME), "sample": digest(cases, vm, SAMPLE)}

    try:
        with cases.boot("first", disks=(disks["first"],)) as first, cases.boot("second", disks=(disks["second"],)) as second:
            original = enter("first", first)
            untouched = enter("second", second)
            layers(cases, first)
            edited, removed = changes(cases, first, original)
            room, full = capacity(cases, first)
            marker = f"ferox-marker-{secrets.token_hex(4)}"
            planted = plant(cases, first, marker)
            together = {"second": leftovers(cases, second, marker), "bothAnswer": [cases.ask(vm, "echo $((6 * 7))") for vm in (first, second)],
                        "home": digest(cases, second, HOME) == original["home"], "sample": digest(cases, second, SAMPLE) == original["sample"]}
            off(cases, second)
            still = leftovers(cases, first, marker)
            off(cases, first)
        with cases.boot("after-ordinary-end", disks=(disks["first"],)) as vm:
            fresh = enter("after-ordinary-end", vm)
            found = [leftovers(cases, vm, marker)]
            marker = f"ferox-marker-{secrets.token_hex(4)}"
            again = plant(cases, vm, marker)
            vm.cut_power()
        with cases.boot("after-interruption", disks=(disks["first"],)) as vm:
            enter("after-interruption", vm)
            found.append(leftovers(cases, vm, marker))
            off(cases, vm)
    except SerialClosed as error:
        raise OSError(f"a guest ended too early: {error}") from error
    everywhere = {"places": list(PLACES), "logged": 1}
    if not planted == still == again == everywhere:
        raise OSError(f"a marker was not planted: {planted}, {still}, {again}")
    outside = {"isoUnchanged": sha256(cases.args.iso) == cases.iso_sha256, "disksUnchanged": {name: sha256(path) for name, path in disks.items()} == before}
    unchanged, nothing = {"isoUnchanged": True, "disksUnchanged": True}, {"places": [], "logged": 0}
    for path in disks.values():
        path.unlink()

    cases.case("OSB-298/edited", f"Add a line to {HOME}, a file of the image, and compare it with the image's own copy.",
               expected="The session sees the change while the underlying object stays identical.",
               require={"view": True, "lastLine": "# mine", "base": True, "layer": "yes", **unchanged}, observed={**edited, **outside})
    cases.case("OSB-298/next-start", "Start again after the first session has ended.",
               expected="The original content returns without the previous edit.",
               require={"asOriginal": True, "besideIt": True, **unchanged},
               observed={"asOriginal": fresh["home"] == original["home"], "besideIt": together["home"], "sha256": original["home"], **outside})
    cases.case("OSB-299/removed", f"Remove {SAMPLE}, a file of the image, in the running session.",
               expected="The active view changes without altering base bytes.",
               require={"view": "gone", "base": True, "layer": "character special file 0:0", **unchanged}, observed={**removed, **outside})
    cases.case("OSB-299/other-guest", "Look for the file in a guest that ran beside the first, and in the next start.",
               expected="The sample reappears with its original content.",
               require={"besideIt": True, "nextStart": True, **unchanged},
               observed={"besideIt": together["sample"], "nextStart": fresh["sample"] == original["sample"], "sha256": original["sample"], **outside})
    cases.case("OSB-300/below-the-limit", "Write 16 MiB of random bytes, far below the limit of the memory layer.",
               expected="The designated layer accounts for the bytes.", require={"limit": 256 * MIB, "accounted": True}, observed=room)
    cases.case("OSB-300/at-the-limit", "Write until nothing more fits. Then remove the files.",
               expected="Show a clear failure with unchanged base and neighboring storage.",
               require={"status": 1, "message": full["error"], "full": True, "baseUnchanged": True, "diskMounted": "", "stillAnswers": "15",
                        "givenBack": True, **unchanged}, observed={**full, **outside})
    machines, boots = zip(*(ids[name] for name in ("first", "second")))
    cases.case("OSB-301/two-guests", "Run two machines from one ISO file at the same time, each with its own memory and its own disk.",
               expected="Each identifies the same base and different session markers.",
               require={"sameBase": True, "machineIds": 2, "bootIds": 2, "bothAnswer": ["42", "42"], **unchanged},
               observed={"sameBase": bases["first"] == bases["second"], "baseSha256": bases["first"], "machineIds": len(set(machines)),
                         "bootIds": len(set(boots)), "bothAnswer": together["bothAnswer"], **outside},
               limits=("The IDs were compared and are not recorded.",))
    cases.case("OSB-301/marker-in-one", "Leave a marker in every writable place and in the log of the first, while the second runs.",
               expected="The second instance never observes the marker.",
               require={"first": everywhere, "second": nothing, "firstAfterwards": everywhere},
               observed={"first": planted, "second": together["second"], "firstAfterwards": still})
    for criterion, situation, expected, one, other, seen in (
            ("ordinary-end", "Power the first session off, and start again.", "Session identity changes and the base digest remains stable.",
             "first", "after-ordinary-end", found[0]),
            ("interrupted", "Leave a new marker, cut the power, and start again.", "No old volatile marker reappears on fresh startup.",
             "after-ordinary-end", "after-interruption", found[1])):
        cases.case(f"OSB-302/{criterion}", situation, expected=expected,
                   require={**nothing, "newMachineId": True, "newBootId": True, "sameBase": True, **unchanged},
                   observed={**seen, "newMachineId": ids[one][0] != ids[other][0], "newBootId": ids[one][1] != ids[other][1],
                             "sameBase": bases[one] == bases[other], "baseSha256": bases[other], **outside},
                   limits=("The IDs were compared and are not recorded.",))


if __name__ == "__main__":
    sys.exit(main(__doc__, __file__, [sessions]))
