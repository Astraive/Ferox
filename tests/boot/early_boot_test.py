#!/usr/bin/env python3
"""Look at the initramfs of a finished ISO, make it again, and start it without a boot loader.

  sudo python3 tests/boot/early_boot_test.py files --iso ISO --work DIR --out DIR
  python3 tests/boot/early_boot_test.py vm --iso ISO --work DIR --accel kvm --out DIR

`files` unpacks the ISO into WORK and leaves the kernel and the initramfs there for `vm`. Both write one receipt per case
to OUT. A direct start tests the first programs. It says nothing about firmware, boot loaders or the ISO's boot entries.
Exit status 1 when a case failed.
"""
from datetime import UTC, datetime
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys

sys.dont_write_bytecode = True  # keep the checkout clean, also when this runs under sudo
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "image")]

from boot_test import repository_state  # noqa: E402
from ferox_image import boot_path, initramfs  # noqa: E402
from ferox_image.documents import Refusal  # noqa: E402
from serial_vm import SerialTimeout, SerialVM, VMUnavailable, sha256  # noqa: E402

CHECK = ROOT / "scripts/check-early-boot.py"
PROCEDURE = ("tests/boot/early_boot_test.py", "tests/boot/serial_vm.py", "tests/image/remake_initramfs.sh",
             "scripts/check-early-boot.py", "scripts/check-image.py", "image/ferox_image/boot_path.py", "image/early-boot.json", "image/ferox_image/early_boot.py",
             "image/ferox_image/initramfs.py", "image/ferox_image/modules.py")
EARLY_PROMPT = r"\[rootfs [^\]]*\]# "
FIRST_LINE = r"\[ +0\.000000\](?:\[ *T\d+\])? Linux version ([^\n]+)\n"
PANIC = r"Kernel panic - not syncing[^\n]*"
FILES = {"id": "live-initramfs-files", "modality": "synthetic",
         "configuration": "The initramfs of the ISO, read and made again on the build machine"}


def procedure_revision() -> str:
    return hashlib.sha256(b"".join((ROOT / name).read_bytes() for name in PROCEDURE)).hexdigest()


class Cases:
    """Runs cases and writes a receipt for each. `check` returns why a case failed, or None, and what was seen."""

    def __init__(self, iso: Path, out: Path):
        self.iso, self.out, self.failed = iso, out, False
        self.revision, self.dirty = repository_state()
        self.subject = {"kind": "image", "identity": iso.name, "sha256": sha256(iso)}
        out.mkdir(parents=True, exist_ok=True)

    def run(self, criterion: str, target: dict, limits: list[str], check) -> None:
        try:
            reason, seen = check()
        except (OSError, SerialTimeout, Refusal, subprocess.CalledProcessError) as error:
            reason, seen = str(error), "The case stopped early"
        self.failed |= bool(reason)
        run = "/".join(os.environ.get(name, "") for name in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY")) + \
            f"/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}, attempt {os.environ.get('GITHUB_RUN_ATTEMPT', '')}, job log"
        receipt = {
            "schemaVersion": "1.0", "criterionId": criterion, "source": {"revision": self.revision},
            "subject": self.subject, "target": target,
            "procedure": {"id": PROCEDURE[0], "revision": procedure_revision()},
            "observation": {
                "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": "Fail" if reason else "Pass",
                "evidencePointer": run if "GITHUB_RUN_ID" in os.environ else str(self.out), "result": seen,
                "limitations": limits + (["The checkout had local changes on top of the source revision."]
                                         if self.dirty else [])}}
        if reason:
            receipt["observation"]["rationale"] = reason
        name = criterion.lower().replace("/", "-")
        (self.out / f"{name}-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        print(f"RECEIPT {json.dumps(receipt)}", flush=True)  # for the job's log


def run(*command, **options) -> str:
    result = subprocess.run(list(map(str, command)), capture_output=True, text=True, check=False, **options)
    if result.returncode:
        print(result.stdout, result.stderr, sep="\n", file=sys.stderr)
        result.check_returncode()
    return result.stdout


# Files.

def packed_tree(directory: Path) -> list[initramfs.Member]:
    """The tree that mkinitcpio packed, read from the disk. It packs every entry as root and with time 0."""
    result = []
    for path in directory.rglob("*"):
        state = path.lstat()
        content = (str(path.readlink()).encode() if path.is_symlink() else
                   path.read_bytes() if stat.S_ISREG(state.st_mode) else b"")
        result.append(initramfs.Member(path.relative_to(directory).as_posix(), state.st_mode, 0, 0, 0, content))
    return sorted(result, key=lambda member: member.name.encode())


def files(cases: Cases, work: Path) -> None:
    work.mkdir(parents=True)
    mount, root = work / "iso", work / "root"
    mount.mkdir()
    run("mount", "-o", "ro,loop", cases.iso, mount)
    try:
        payload = mount / "ferox/x86_64/airootfs.sfs"
        for name in ("vmlinuz-linux", "initramfs-linux.img"):
            (work / name).write_bytes((mount / "ferox/boot/x86_64" / name).read_bytes())
        run("unsquashfs", "-quiet", "-no-progress", "-d", root, payload)
        shipped = work / "initramfs-linux.img"
        report = json.loads(run(sys.executable, "-B", CHECK, "image", "--root", root, "--initramfs", shipped,
                                "--payload", payload))
    finally:
        run("umount", mount)
    (cases.out / "early-boot.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"REPORT {json.dumps({key: value for key, value in report.items() if key not in ('contents', 'programs')})}")
    for row in report["contents"]:
        print(f"CONTENT {row['path']}\t{row['origin']}\t{row['consumer']}")
    limits = ["The files were read, and nothing was started."]

    def needs():
        stages = {row["target"]: len(row["stages"]) for row in report["sequence"]}
        return None, (f"initramfs {report['initramfs']}, release {report['release']}: every need of "
                      f"{', '.join(stages)} is built in or in the initramfs before its first use, in "
                      f"{max(stages.values())} stages. Transports: "
                      + "; ".join(f"{item['transport']} ({item['status']}) through "
                                  + ", ".join(f"{link['driver']} [{link['provider']}]" for link in item["path"])
                                  for item in report["transports"])
                      + f". Root {report['payload']['format']} with {report['payload']['compression']}, "
                      f"{report['payload']['option']} set. Consoles approved from the kernel's first message: "
                      + ", ".join(report["consoles"]) + ".")

    def modules():
        early = [item for item in report["earlyFirmware"] if item.get("path", "") is not None]
        absent = [item for item in report["earlyFirmware"] if item not in early]
        return None, (f"{len(report['modules'])} modules of {report['release']}: {', '.join(report['modules'])}. No other module is "
                      f"packed. Lookup files name {report['lookup']['modules']} modules and nothing absent. Early firmware: "
                      + ", ".join(f"{item['name']} for {item['consumer']}, from {item['package']}, {item['digest']}, "
                                  f"redistribution {item['review']}" for item in early)
                      + ". Asked for, but in no package: "
                      + (", ".join(f"{item['name']} for {item['consumer']}" for item in absent) or "nothing")
                      + ". Only in the root: " + ", ".join(f"{name} ({item['files']} files, {item['review']})"
                                                           for name, item in report["lateFirmware"].items()) + ".")

    def contents():
        return None, (f"{len(report['contents'])} entries, {report['sizeBytes']} bytes, each with an origin and a consumer. "
                      f"{len(report['programs'])} programs and scripts find their interpreter and libraries inside, and "
                      f"{len(report['commands'])} commands of the start lead to one of them. "
                      f"{len(report['directories'])} directories are 0755 and 0:0. /{report['entry']['entry']} is "
                      f"{report['entry']['mode']}, {report['entry']['digest']}.")

    def shared_payload():
        paths = json.loads(run(sys.executable, "-B", ROOT / "scripts/check-image.py", "iso", cases.iso))["paths"]
        shared, routes = paths["shared"], []
        for name, route in paths["routes"].items():
            entry, loader = route["entries"][0], route["loader"]
            routes.append(f"{name}: catalog sector {loader['sector']}, {loader['asset']} {loader['digest']}, entry "
                          f"{entry['label']}, {entry['kernel']['path']}, {entry['initramfs'][0]['path']}, consoles "
                          f"{' '.join(entry['consoles'])}")
        own = shared["initramfs"] == [report["initramfs"]] and shared["kernel"] == f"sha256:{sha256(work / 'vmlinuz-linux')}"
        return (None if own else "the loaders start other files than the ones looked at here"), (
            f"Both routes start the kernel {shared['kernel']}, the initramfs {shared['initramfs'][0]} and {shared['root']} of the "
            f"medium {shared['medium']}. " + "; ".join(routes) + ". Started: " + paths["started"])

    cases.run("BLD-013/shared-payload", FILES, limits, shared_payload)
    cases.run("SYS-002/early-needs", FILES, limits, needs)
    cases.run("SYS-003/early-modules-and-firmware", FILES, limits, modules)
    cases.run("OSB-121/contents", FILES, limits, contents)

    remade = work / "remade"
    run(ROOT / "tests/image/remake_initramfs.sh", root, remade)

    def orders():
        listed = dict(line.split() for line in (remade / "orders.txt").read_text().splitlines())
        digests = {name: sha256(path) for name, path in (("ISO", shipped), ("first", remade / "first.img"),
                                                         ("second", remade / "second.img"))}
        for name in ("first", "second"):  # says which entry differs, if one does
            run(sys.executable, "-B", CHECK, "compare", shipped, remade / f"{name}.img")
        reason = ("the directory orders were equal, so nothing was shown" if listed["first"] == listed["second"] else
                  None if len(set(digests.values())) == 1 else "the bytes differ")
        return reason, (f"Directory orders {listed['first'][:16]} and {listed['second'][:16]}. Archives: "
                        + ", ".join(f"{name} sha256 {digest}" for name, digest in digests.items()))

    def changed():
        both = [initramfs.read_archive(path.read_bytes()).segments for path in (shipped, remade / "changed.img")]
        found = [item for before, after in zip(*both, strict=True) for item in initramfs.compare(before[1], after[1])]
        reason = None if [item.subject for item in found] == ["usr/bin/losetup"] and \
            found[0].message == "mode 0755 became 0700" else "not exactly the changed entry was reported"
        return reason, (f"Reported: {'; '.join(map(str, found))}. Archives sha256 {sha256(shipped)} and "
                        f"{sha256(remade / 'changed.img')}")

    def read_back():
        tree, = (remade / "first").glob("mkinitcpio.*")
        archive = initramfs.read_archive((remade / "first.img").read_bytes())
        found = [item for (_, members), name in zip(archive.segments, ("early", "root"), strict=True)
                 for item in initramfs.compare(packed_tree(tree / name), members)]
        kinds: dict[str, int] = {}
        for _, members in archive.segments:
            for member in members:
                kind = "executable" if member.kind == "file" and member.mode & 0o111 else member.kind
                kinds[kind] = kinds.get(kind, 0) + 1
        return "; ".join(map(str, found[:10])) or None, (
            "mkinitcpio packed with bsdtar; this repository's own reader found the same types, digests, links, modes and "
            "order as in the tree on the disk: " + ", ".join(f"{count} {kind}" for kind, count in sorted(kinds.items())))

    def truncated():
        data = shipped.read_bytes()
        copies = {"the compressed end": data[:-64]}
        start = data.index(initramfs.ENCODINGS["zstd"][0], initramfs.read_segment(data, 0)[1])
        content = initramfs.unpack(data[start:], "zstd")
        last = initramfs.read_segment(content, 0)[0][-1]
        end = content.rindex(b"070701", 0, content.rindex(b"TRAILER!!!") - 110)  # the header of the last entry
        copies["the last entry"] = data[:start] + content[:end + 60]
        reports = []
        for name, copy in copies.items():
            try:
                initramfs.read_archive(copy)
                return f"a copy without {name} was accepted", name
            except Refusal as refusal:
                reports.append(f"without {name}: {refusal.diagnostics[0].code}, {refusal.diagnostics[0].message}")
        return None, f"Disposable copies of the ISO's initramfs, whose last entry is {last.name}. " + "; ".join(reports)

    for criterion, check in (("OSB-127/other-orders", orders), ("OSB-127/changed-mode", changed),
                             ("OSB-128/read-back", read_back), ("OSB-128/truncated", truncated)):
        cases.run(criterion, FILES, limits, check)


# Virtual machine.

def vm(cases: Cases, work: Path, accel: str) -> None:
    kernel, archive = work / "vmlinuz-linux", work / "initramfs-linux.img"
    digests = {"ferox.kernel": sha256(kernel), "ferox.initramfs": sha256(archive)}
    version = re.search(rb"\d[\w.-]* \(\S+@\S+\) #[^\0]+", kernel.read_bytes())[0].decode()
    members = initramfs.read_archive(archive.read_bytes()).members
    # The two identities that a boot entry of this ISO asks for.
    medium = boot_path.Medium.open(cases.iso)
    entry, = boot_path.syslinux_entries(medium.content("/boot/syslinux/syslinux.cfg").decode())
    request = " ".join(f"{name}={entry.values(name)[0]}" for name in ("archisobasedir", "archisosearchuuid", "ferox.image"))
    wait = 120 if accel == "kvm" else 900
    limits = ["QEMU loaded the kernel and the initramfs itself. No firmware, boot loader or boot entry of the ISO was used.",
              "One observation in a virtual machine; not evidence about physical hardware or speed."]
    # The ISO's own entries keep the kernel's default level, which shows only warnings and errors.
    command = "console=ttyS0,115200 loglevel=7 " + " ".join(f"{key}={value}" for key, value in digests.items())

    def machine(name: str, append: str, **options) -> SerialVM:
        return SerialVM(kernel=kernel, append=f"{command} {append}", accel=accel, out_dir=cases.out / name, **options)

    def target(name: str, guest: SerialVM, devices: str) -> dict:
        identity = guest.identity
        firmware = ", ".join(f"{Path(path).name} sha256 {digest}" for path, digest in identity.get("firmwareFiles", {}).items())
        return {"id": f"x86_64-qemu-direct-{accel}-{name}", "modality": "vm",
                "configuration": f"QEMU {identity.get('qemu', 'not started')}, machine {identity.get('machine', '')}, "
                                 f"accelerator {identity.get('accelerator', '')}, direct start of vmlinuz-linux sha256 "
                                 f"{digests['ferox.kernel']}{devices}, firmware before it: {firmware or 'not started'}, 2048 MiB, 2 vCPU, serial ttyS0,115200n8"}

    def observe(name: str, guest: SerialVM, devices: str, check) -> None:
        seen: list[str] = []

        def attempt():
            with guest:
                reason = check(guest, seen)
            return reason, ". ".join(seen)
        result = None
        try:
            result = attempt()
        except (SerialTimeout, VMUnavailable) as error:
            result = str(error), ". ".join(seen) or "Nothing was seen"
        cases.run(f"OSB-130/{name}", target(name, guest, devices), limits, lambda: result)

    with_archive = f", initramfs-linux.img sha256 {digests['ferox.initramfs']}"

    def early_marker(guest: SerialVM, seen: list[str]) -> str | None:
        first = guest.expect(FIRST_LINE, wait)
        seen.append(f"First kernel message on the serial port: Linux version {first[1]}")
        guest.expect(r"Run /init as init process", wait)
        answer = guest.challenge(EARLY_PROMPT, wait)
        seen.append(f"The shell of the initramfs answered {answer.expected}")
        guest.run("dmesg -n 1", EARLY_PROMPT)
        _, line = guest.run("cat /proc/cmdline", EARLY_PROMPT)
        _, running = guest.run("uname -rv", EARLY_PROMPT)
        names = ("init", "hooks/ferox-live", "config", "usr/bin/busybox")
        _, listed = guest.run("sha256sum " + " ".join(f"/{name}" for name in names), EARLY_PROMPT)
        expected = [f"{hashlib.sha256(members[name].content).hexdigest()}  /{name}" for name in names]
        seen.append(f"It runs {running}; its command line names both digests, and its /{', /'.join(names)} have the digests "
                    "that the reader found in the initramfs")
        if not all(f"{key}={value}" in line.split() for key, value in digests.items()):
            return f"the command line is {line}"
        release, _, build = version.partition(" ")
        if running != f"{release} {build[build.index('#'):]}":
            return f"the kernel says {running}, its file {version}"
        return None if listed.splitlines() == expected else f"other files are running: {listed}"

    def no_initramfs(guest: SerialVM, seen: list[str]) -> str | None:
        guest.expect(FIRST_LINE, wait)
        end = guest.expect(PANIC, wait)
        guest.settle(quiet=2, limit=10)
        early = re.search(rf"^:: running|{EARLY_PROMPT}", guest.text(), re.MULTILINE)
        seen.append(f"Last stage: the kernel ran and found no first program or root. {end[0].strip()}. "
                    + ("Early userspace appeared" if early else "No early marker, so early userspace is not reported"))
        return "something started without an initramfs" if early else None

    def usb_drive(guest: SerialVM, seen: list[str]) -> str | None:
        answer = guest.challenge(EARLY_PROMPT, wait)
        guest.run("dmesg -n 1", EARLY_PROMPT)
        _, mounts = guest.run("cat /proc/mounts", EARLY_PROMPT)
        table = {line.split()[1]: line.split() for line in mounts.splitlines() if len(line.split()) > 2}
        medium, root = table.get("/run/archiso/bootmnt", []), table.get("/sysroot", [])
        _, listed = guest.run("lsmod", EARLY_PROMPT)
        drivers = " ".join(sorted(line.split()[0] for line in listed.splitlines()[1:]))
        seen.append(f"The shell after the root was mounted answered {answer.expected}. Medium: {' '.join(medium[:3])}; root: "
                    f"{' '.join(root[:3])}; modules: {drivers}")
        return None if medium[:1] and medium[0].startswith("/dev/sd") and medium[2] == "iso9660" and \
            root[2:3] == ["overlay"] else "the live root did not come from the USB drive"

    observe("early-marker", machine("early-marker", "break=premount", initramfs=archive), with_archive, early_marker)
    observe("no-initramfs", machine("no-initramfs", ""), ", no initramfs", no_initramfs)
    observe("usb-drive", machine("usb-drive", f"{request} break=postmount",
                                 initramfs=archive, iso=cases.iso, usb=True),
            f"{with_archive}, the ISO as a USB drive on qemu-xhci, writes discarded", usb_drive)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("part", choices=("files", "vm"))
    for name in ("iso", "work", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--accel", choices=("tcg", "kvm"), default="tcg")
    args = parser.parse_args()
    cases = Cases(args.iso, args.out)
    if args.part == "files":
        files(cases, args.work)
    else:
        vm(cases, args.work, args.accel)
    return 1 if cases.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
