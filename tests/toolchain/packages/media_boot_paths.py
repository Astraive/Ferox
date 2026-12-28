"""OSB-200, 216, 217, 226 and 232 to 242: what a finished medium leads each firmware to, and what its packing costs.

The loaders are the ones of the locked packages. The kernel, the initramfs and the root are stand-ins.
"""
from pathlib import Path
import gzip
import json
import os
import re
import shutil
import subprocess
import sys

import evidence
from boot_medium import (BOOT, IDENTITY, EPOCH, IMAGE, INPUTS as ENTRY_INPUTS, ROOT, efi_partition, filled, one,
                         packaged_loaders, real_medium, rows, write)
from ferox_image import boot_path, contents, footprint, inventory, iso_layout, medium as plans, packing, root_ledger, targets
from ferox_image.documents import sha256

ROUTES, BUILD, LAYOUT, PACKED = ("image/boot-routes.json", "image/chroot-build.sh", "image/media-layout.json", "image/packed-root.json")
INPUTS = (*ENTRY_INPUTS, ROUTES, BUILD)
BIOS, UEFI = "x86_64-bios", "x86_64-uefi"
FALLBACK, SAME_ROOT = "/efi/boot/bootx64.efi", "/ferox/x86_64/airootfs.sfs"
MEDIUM = ("A small medium with the loaders of the locked packages, made with the tools and arguments of the image build. The kernel, "
          "the initramfs and the root are stand-ins. scripts/build-iso.sh asks the same questions about each real ISO, and stops.")
STATIC = "Files are read, and nothing is started. Only a boot test shows that a computer starts them."
tickets = []


def ticket(identity: str, deliverable: str, *limits: str) -> evidence.Ticket:
    tickets.append(evidence.Ticket(identity, deliverable, limits=limits))
    return tickets[-1]


def policy(work: Path) -> dict:
    return boot_path.read_policy((work / "boot-routes.json").read_bytes())


def review(work: Path, iso: Path) -> dict:
    return boot_path.review(boot_path.Medium.open(iso), rows(work), policy(work))


def row(work: Path, name: str) -> targets.Row:
    return next(item for item in rows(work) if item.id == name)


def told(work: Path, *changes, **options) -> list[dict]:
    """What the review of a changed medium is refused with."""
    with real_medium(work, *changes, **options) as iso:
        return evidence.refusals(lambda: review(work, iso))


def untouched(_tree: Path) -> None:
    pass


def text_of(*command) -> str:
    return subprocess.run(command, check=True, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin:/usr/sbin", "LC_ALL": "C"}).stdout


def patch(iso: Path, offset: int, data: bytes) -> None:
    with iso.open("r+b") as stream:
        stream.seek(offset)
        stream.write(data)


def catalog_place(iso: Path) -> int:
    with iso.open("rb") as stream:
        return iso_layout.descriptors(lambda number: (stream.seek(number * 2048), stream.read(2048))[1], iso.name)[1] * 2048


# --- OSB-200: the size of the root ------------------------------------------------------

root_size = ticket("OSB-200", "Root size attribution",
                   "A root of four files on the file system of the test. A real root has 50,000 paths; scripts/check-root-footprint.py "
                   "makes the same report about it.",
                   "Stored bytes are the blocks that this file system gave to each file. Compression in the image is another question.")


def sized(work: Path, link: bool) -> dict:
    root = work / "root"
    (root / "usr").mkdir(parents=True)
    (root / "usr/library").write_bytes(b"L" * 40960)
    (root / "usr/copy").write_bytes(b"L" * 40960)  # the same content once more, in a file of its own
    (root / "usr/short").write_bytes(b"s" * 100)
    (root / "hostname").write_bytes(b"ferox\n")
    if link:
        os.link(root / "usr/library", root / "usr/second-name")
    paths = inventory.take(root)
    owned = {path: {"beta" if path == "usr/copy" else "alpha": paths[path]} for path in paths if path not in (".", "hostname")}
    origins, found = root_ledger.account(paths, owned, ("hostname",), {"generated": {}, "replaced": {}})
    assert not found, found
    report = footprint.measure(root, gzip.compress(inventory.encode(paths), mtime=0), json.dumps({"paths": origins}).encode())
    # What du counts is the second answer: the blocks of each file once.
    files = [path for path in root.rglob("*") if path.is_file()]
    du = int(text_of("du", "--total", "--block-size=1", *files).splitlines()[-1].split()[0])
    apparent = int(text_of("du", "--total", "--apparent-size", "--block-size=1", *files).splitlines()[-1].split()[0])
    shutil.rmtree(root)
    return {"totals": report["totals"], "du": {"stored": du, "logicalOnce": apparent}, "byOwner": report["byInodeOwner"],
            "byContent": report["byContent"]}


@root_size.reference("Measure the files of a small staged root. Two packages bring the same content, each in a file of its own.",
                     expected="Explain logical size and actual stored bytes separately.",
                     require={"logical": 82026, "stored": True, "du": True, "owners": [["package:alpha"], ["package:beta"], ["profile"]]},
                     inputs=())
def logical_and_stored_size(work):
    report = sized(work, link=False)
    totals = report["totals"]
    return {"logical": totals["logicalPathBytes"], "stored": totals["allocatedEstimateBytes"] == report["du"]["stored"],
            "du": totals["uniqueInodeLogicalBytes"] == report["du"]["logicalOnce"],
            "owners": sorted(item["origins"] for item in report["byOwner"]), "report": report}


@root_size.contrasting("Give one of these files a second name.",
                       expected="Do not inflate the physical payload estimate for shared data.",
                       require={"logicalGrowth": 40960, "storedGrowth": 0, "paths": 5, "files": 4}, inputs=())
def second_link(work):
    before, after = (sized(work, link)["totals"] for link in (False, True))
    return {"logicalGrowth": after["logicalPathBytes"] - before["logicalPathBytes"],
            "storedGrowth": after["allocatedEstimateBytes"] - before["allocatedEstimateBytes"],
            "paths": after["regularPaths"], "files": after["distinctInodes"], "totals": after}


# --- OSB-216 and OSB-217: the packer ----------------------------------------------------

SAMPLE = ("24 MB of made-up files. scripts/compare-packing.py packs the programs of the pinned build root in the same way in the "
          "workflow of these cases; tests/toolchain/observed/packing-comparison.json has what it measured, with times.")
parallel = ticket("OSB-216", "Packer concurrency study", SAMPLE,
                  "One version of mksquashfs, on one kind of computer. An update of it is a new review of image/packed-root.json.")
cost = ticket("OSB-217", "Payload trade-off report", SAMPLE,
              "Times are not in a record that has to be the same on every computer. No number here is a promise about another one.")


def sample(root: Path, seed: int = 1) -> None:
    """Files that compress a little and in different time, so that several threads do not finish in order."""
    for number in range(240):
        path = root / f"part-{number % 12:02}/file-{number:03}"
        path.parent.mkdir(parents=True, exist_ok=True)
        block = b"".join(sha256(f"{seed} {number} {line}".encode()).encode() for line in range(1 + number * 37 % 400))
        path.write_bytes((block * (1 + number * 7 % 9))[:number * 1777 % 200_000 + 1])
    big = b"".join(sha256(f"{seed} big {line}".encode()).encode() + b"\0" * (line % 90) for line in range(90_000))
    (root / "big").write_bytes(big)
    for path in (root, *root.rglob("*")):
        os.utime(path, (1797292800, 1797292800))


def packing_tool():
    sys.path.insert(0, str(evidence.ROOT / "scripts"))
    return __import__("compare-packing")


def measured(work: Path, processors: list[int]) -> dict:
    root = work / "root"
    sample(root)
    report = packing_tool().measure(root, "the pinned build root", processors, work)
    shutil.rmtree(root)
    return report


@parallel.reference("Pack one root with one processor and with four, in each format that a start could read.",
                    expected="Compare the exact bytes and document any required pinning.",
                    require={"tried": ["1", "4"], "sameBytes": {"squashfs-zstd": True, "squashfs-xz": True}, "pinning": "none",
                             "sameRootBack": True}, inputs=(PACKED,))
def two_numbers_of_processors(work):
    report = measured(work, [1, 4])
    same = {name: item["sameBytes"] for name, item in report["processors"].items()}
    return {"tried": report["processors"]["squashfs-zstd"]["tried"], "sameBytes": same,
            "pinning": "none" if all(same.values()) else "the number of processors",
            "sameRootBack": all(one["readBack"]["sameRoot"] for one in report["runs"]), "root": report["root"],
            "writer": report["writer"], "payloads": [[one["id"], one["payload"]] for one in report["runs"]]}


def run_of(name: str, root: str = "sha256:" + "a" * 64, kind: str = "the pinned build root", **settings: str) -> dict:
    return {"id": name, "input": root, "class": kind, "settings": {"-comp": "zstd", "-Xcompression-level": "15", "-b": "1M", **settings}}


@parallel.contrasting("Change the level of the compression between the two runs, too.",
                      expected="Reject the runs as controls for a parallelism comparison.",
                      require={"refused": [{"code": "other-setting", "path": "/runs/1/settings/-Xcompression-level",
                                            "subject": "four", "related": ["15", "19"]}], "control": []}, inputs=())
def other_compression(work):
    one_processor = run_of("one", **{"-processors": "1"})
    four = run_of("four", **{"-processors": "4"})
    changed = run_of("four", **{"-processors": "4", "-Xcompression-level": "19"})
    return {"refused": evidence.refusals(lambda: packing.comparable([one_processor, changed], {"-processors"})),
            "control": evidence.refusals(lambda: packing.comparable([one_processor, four], {"-processors"}))}


@cost.reference("Pack one root in each eligible format, and read it back.",
                expected="Report observed values with the execution class and input digest.",
                require={"formats": ["squashfs-zstd", "squashfs-xz"], "class": "the pinned build root", "oneInput": True, "timed": True},
                inputs=(PACKED,))
def eligible_formats(work):
    report = measured(work, [4])
    return {"formats": [one["format"] for one in report["runs"]], "class": report["class"],
            "oneInput": {one["input"] for one in report["runs"]} == {report["root"]["identity"]},
            "timed": all(one["readBack"]["seconds"] > 0 for one in report["runs"]), "root": report["root"],
            "payloads": [{"format": one["format"], "bytes": one["payload"]["bytes"], "settings": one["settings"]}
                         for one in report["runs"]], "selected": report["selected"]}


@cost.contrasting("Compare a run of this root with one of another root.",
                  expected="Mark the measurements incomparable for compression selection.",
                  require={"refused": ["other-input"]}, inputs=())
def other_root(work):
    identities = []
    for seed in (1, 2):
        sample(work / "root", seed)
        identities.append(inventory.identity(inventory.take(work / "root")))
        shutil.rmtree(work / "root")
    runs = [run_of("first", identities[0]), run_of("second", identities[1], **{"-comp": "xz"})]
    found = evidence.refusals(lambda: packing.comparable(runs, packing_tool().COMPRESSION))
    return {"refused": [item["code"] for item in found], "diagnostics": found}


# --- OSB-226: the ways to present one file ------------------------------------------------

transports = ticket("OSB-226", "Transport representation table", MEDIUM, STATIC,
                    "The USB drive is the file itself, read through its partition table. tests/boot/early_boot_test.py starts the real "
                    "ISO as a USB drive in a virtual machine.")


@transports.reference("Resolve both firmware entries of one file as an optical disc and as a USB drive. sfdisk reads the table, too.",
                      expected="The expected layout resolves from the same bytes.",
                      require={"table": {BIOS: ["optical", "removable"], UEFI: ["optical", "removable"]}, "sameLoaders": True,
                               "sameFile": True, "sfdisk": True}, inputs=INPUTS)
def one_file_two_transports(work):
    with real_medium(work) as iso:
        before = contents.file_digest(iso)
        table = review(work, iso)["transports"]
        parts = json.loads(text_of("sfdisk", "--json", iso))["partitiontable"]["partitions"]
        esp = next(part for part in parts if part["type"].lower() in ("ef", "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"))
        same = before == contents.file_digest(iso)
    return {"table": {name: [way for way, item in ways.items() if item["status"] == "resolved"] for name, ways in table.items()},
            "sameLoaders": table[UEFI]["optical"]["digest"] == table[UEFI]["removable"]["digest"]
            and table[BIOS]["optical"]["start"] == table[BIOS]["removable"]["start"], "sameFile": same,
            "sfdisk": esp["start"] * 512 == table[UEFI]["removable"]["partition"]["start"], "places": table}


@transports.contrasting("Ask for a start over the network, and for one that nobody declared.",
                        expected="Record an explicit exclusion rather than claiming universal hybrid support.",
                        require={"network": one("excluded-transport", "/transports/network", BIOS, "network"),
                                 "floppy": one("excluded-transport", "/transports/floppy-emulation", UEFI, "floppy-emulation"),
                                 "undeclared": one("excluded-transport", "/transports/thunderbolt", UEFI, "thunderbolt")}, inputs=INPUTS)
def excluded_transports(work):
    with real_medium(work) as iso:
        opened, routes, table = boot_path.Medium.open(iso), review(work, iso)["routes"], policy(work)

        def ask(name, way):
            return evidence.refusals(lambda: boot_path.transport(opened, row(work, name), routes[name]["loader"], way, table))
        return {"network": ask(BIOS, "network"), "floppy": ask(UEFI, "floppy-emulation"), "undeclared": ask(UEFI, "thunderbolt"),
                "reasons": {name: item["reason"] for name, item in table["transports"].items() if item["status"] == "excluded"}}


# --- OSB-232: BIOS and a USB drive ----------------------------------------------------------

bios_drive = ticket("OSB-232", "BIOS transport comparison", MEDIUM, STATIC, "No physical computer was used.")


@bios_drive.reference("Read the first sector, which a BIOS runs from a USB drive, and follow the place in it.",
                      expected="Record the loader location for that representation.",
                      require={"status": "resolved", "loader": "/boot/syslinux/isolinux.bin", "samePlaceAsDisc": True,
                               "packagedCode": True}, inputs=INPUTS)
def boot_code_to_loader(work):
    with real_medium(work) as iso:
        ways = review(work, iso)["transports"][BIOS]
        place = iso_layout.files(iso)[0]["/boot/syslinux/isolinux.bin"]
    drive = ways["removable"]
    return {"status": drive["status"], "loader": drive["loader"], "samePlaceAsDisc": drive["start"] == place["start"],
            "packagedCode": drive["bootCode"]["digest"] == sha256(packaged_loaders().boot_code), "ways": ways}


@bios_drive.contrasting("Write the same medium for optical discs only, without code in the first sector.",
                        expected="Leave removable BIOS readiness unverified.",
                        require={"optical": "resolved", "removable": "unverified",
                                 "build": one("unverified-transport", "/transports/removable", BIOS)}, inputs=INPUTS)
def optical_only(work):
    with real_medium(work, boot_code=False) as iso:
        report = review(work, iso)
    ways = report["transports"][BIOS]
    return {"optical": ways["optical"]["status"], "removable": ways["removable"]["status"], "reason": ways["removable"]["reason"],
            "build": evidence.refusals(lambda: boot_path.check_transports(report))}


@bios_drive.contrasting("Let the first sector name another place than that of the loader.",
                        expected="The code would load something else, so the medium is refused.",
                        require={"refused": one("stale-boot-code", "/first-sector", BIOS)}, inputs=INPUTS)
def other_place(work):
    with real_medium(work) as iso:
        patch(iso, boot_path.POINTER, (8).to_bytes(8, "little"))
        return {"refused": evidence.refusals(lambda: review(work, iso))}


# --- OSB-233: the processor of the UEFI loader ------------------------------------------------

machine = ticket("OSB-233", "EFI binary target report",
                 "The headers of the packaged programs are read, and nothing is started. objdump of binutils is the second reader.",
                 "Secure Boot is excluded: the program has no signature.")


def second_reader(work: Path, data: bytes) -> str:
    (work / "program.efi").write_bytes(data)
    found = re.search(r"file format (\S+)", text_of("objdump", "--file-headers", work / "program.efi"))[1]
    (work / "program.efi").unlink()
    return found


@machine.reference("Compare the header of the packaged loader with the row of the target policy.",
                   expected="The actual executable matches the firmware tuple.",
                   require={"row": UEFI, "firmware": "uefi", "machine": "x86_64", "objdump": "pei-x86-64"}, inputs=(ENTRY_INPUTS[0],))
def packaged_loader(work):
    data = packaged_loaders().uefi
    return {**boot_path.check_asset(row(work, UEFI), data, FALLBACK), "objdump": second_reader(work, data)}


@machine.contrasting("Put the package's loader for 32-bit UEFI there, under the name of the 64-bit one.",
                     expected="Report the mismatch even if the filename looks correct.",
                     require={"refused": one("mismatched-loader", FALLBACK, UEFI, "uefi", "i386"), "objdump": "pei-i386"},
                     inputs=(ENTRY_INPUTS[0],))
def loader_of_other_processor(work):
    data = packaged_loaders().uefi_ia32
    return {"refused": evidence.refusals(lambda: boot_path.check_asset(row(work, UEFI), data, FALLBACK)),
            "objdump": second_reader(work, data), "digest": sha256(data)}


# --- OSB-234: the one name that UEFI looks for ------------------------------------------------------

fallback = ticket("OSB-234", "EFI discovery path table", MEDIUM, STATIC,
                  "The saved variables are a made-up list. No firmware state is read or written.")
ELSEWHERE = "/efi/ferox/systemd-bootx64.efi"


@fallback.reference("Open the EFI partition of the medium as a firmware does, and look for the loader without any saved variable.",
                    expected="Resolve the approved default entry without saved boot variables.",
                    require={"architecture": "x86_64", "path": FALLBACK, "mtype": True, "saved": []}, inputs=INPUTS)
def default_entry(work):
    with real_medium(work) as iso:
        part = next(item for item in iso_layout.inspect(iso)["partitions"] if item["efiSystem"])
        name, data = boot_path.fallback_loader(boot_path.fat_of(iso, part["start"]), row(work, UEFI))
        subprocess.run(["mcopy", "-i", f"{iso}@@{part['start']}", "::/EFI/BOOT/BOOTx64.EFI", work / "copy"], check=True)
        same = (work / "copy").read_bytes() == data == packaged_loaders().uefi
        (work / "copy").unlink()
    return {"architecture": row(work, UEFI).architecture, "path": name, "mtype": same, "saved": [], "digest": sha256(data)}


@fallback.contrasting("Move the loader to another directory. Keep a boot variable of one computer that names the new place.",
                      expected="Reject reliance on machine-specific saved state.",
                      require={"savedPathExists": True, "refused": one("no-fallback-loader", FALLBACK, UEFI, ELSEWHERE)}, inputs=INPUTS)
def saved_variable_only(work):
    saved = {"BootOrder": ["0001"], "Boot0001": ELSEWHERE}

    def move(esp):
        (esp / "EFI/ferox").mkdir()
        (esp / "EFI/BOOT/BOOTx64.EFI").rename(esp / "EFI/ferox/systemd-bootx64.efi")
    with real_medium(work, untouched, move) as iso:
        part = next(item for item in iso_layout.inspect(iso)["partitions"] if item["efiSystem"])
        there = boot_path.fat_of(iso, part["start"]).content(saved[f"Boot{saved['BootOrder'][0]}"]) == packaged_loaders().uefi
        return {"savedPathExists": there, "saved": saved, "refused": evidence.refusals(lambda: review(work, iso))}


# --- OSB-235: the EFI system partition ------------------------------------------------------------------

partition = ticket("OSB-235", "EFI filesystem inventory", MEDIUM, "mshowfat of mtools is the second reader of the places.")


def staged(work: Path, change=untouched) -> tuple[Path, Path]:
    """The files of the partition and the partition, made like the ones of a medium."""
    write(work, untouched, change, loaders=packaged_loaders(), keep=True).unlink()
    shutil.rmtree(work / "disc")
    return work / "esp", work / "esp.img"


def planned_files(work: Path, files: dict[str, Path]) -> None:
    """The plan of the build for the partition alone: image/media-layout.json without the files of the medium."""
    layout = contents.read_layout((work / "media-layout.json").read_bytes())
    plans.asset_map({**layout, "boot": {}, "records": {}, "root": {**layout["root"], "path": SAME_ROOT}},
                    {SAME_ROOT: files["/loader/loader.conf"]}, files)


def for_32_bit(esp: Path) -> None:
    (esp / "EFI/BOOT/BOOTIA32.EFI").write_bytes(packaged_loaders().uefi_ia32)


def shown(image: Path, name: str) -> list[list[int]]:
    """The clusters of a file as mshowfat prints them: <3-49> or <50>."""
    found = re.findall(r"<(\d+)(?:-(\d+))?>", text_of("mshowfat", "-i", image, f"::{name}"))
    return [[int(first), int(last or first)] for first, last in found]


@partition.reference("Make the partition with the packaged loader, its settings, the kernel and the initramfs, and list it.",
                     expected="Its file list and extents match the plan.",
                     require={"files": ["/EFI/BOOT/BOOTIA32.EFI", "/EFI/BOOT/BOOTx64.EFI", f"/{BOOT}/initramfs-linux.img",
                                        f"/{BOOT}/vmlinuz-linux", "/loader/entries/01-ferox.conf", "/loader/loader.conf"],
                              "clusters": True, "mshowfat": True, "fat": 32}, inputs=(*INPUTS, LAYOUT))
def planned_partition(work):
    esp, image = staged(work, for_32_bit)
    files = plans.tree(esp)
    planned_files(work, files)
    held = plans.partition_inventory(image, files, EPOCH)
    fat, size = boot_path.fat_of(image), held["clusterBytes"]
    data = fat.start * fat.sector
    clusters = {name: [[(item["start"] - data) // size + 2, (item["start"] - data + item["bytes"]) // size + 1]
                       for item in entry["extents"]] for name, entry in held["files"].items()}
    result = {"files": sorted(held["files"]), "clusters": all(
        sum(item["bytes"] for item in entry["extents"]) == -(-files[name].stat().st_size // size) * size
        for name, entry in held["files"].items()), "mshowfat": all(shown(image, name) == places for name, places in clusters.items()),
        "fat": held["fat"], "inventory": held}
    shutil.rmtree(esp)
    image.unlink()
    return result


@partition.contrasting("Leave out the kernel that the loader's entry names. Then leave it out only in the finished partition.",
                       expected="Report the incomplete EFI image before integrating it.",
                       require={"plan": [["unsatisfied-input", f"partition/{BOOT}/vmlinuz-linux"]] * 2,
                                "image": [["unsatisfied-input", f"partition/{BOOT}/vmlinuz-linux"]]}, inputs=(*INPUTS, LAYOUT))
def absent_dependency(work):
    esp, image = staged(work, for_32_bit)
    files = plans.tree(esp)
    subprocess.run(["mdel", "-i", image, f"::/{BOOT}/vmlinuz-linux"], check=True)
    late = evidence.refusals(lambda: plans.partition_inventory(image, files, EPOCH))
    del files[f"/{BOOT}/vmlinuz-linux"]
    early = evidence.refusals(lambda: planned_files(work, files))
    shutil.rmtree(esp)
    image.unlink()
    return {"plan": [[item["code"], item["path"]] for item in early], "image": [[item["code"], item["path"]] for item in late]}


# --- OSB-236: the catalog entry for UEFI --------------------------------------------------------------------

catalog = ticket("OSB-236", "UEFI catalog inspection", MEDIUM, STATIC, "xorriso, which wrote the catalog, is also the second reader.")


@catalog.reference("Resolve the catalog's entry for UEFI, and the one for BIOS beside it.",
                   expected="The correct EFI image is selected independently of the BIOS entry.",
                   require={"platforms": ["bios", "uefi"], "uefiIsPartition": True, "biosIsLoader": True, "xorriso": True}, inputs=INPUTS)
def entry_for_each_firmware(work):
    with real_medium(work) as iso:
        entries = {item["platform"]: item for item in iso_layout.boot_catalog(iso)}
        part = next(item for item in iso_layout.inspect(iso)["partitions"] if item["efiSystem"])
        loader = iso_layout.files(iso)[0]["/boot/syslinux/isolinux.bin"]
        routes = review(work, iso)["routes"]
        listed = subprocess.run(["xorriso", "-indev", iso, "-report_el_torito", "plain"], check=True, capture_output=True, text=True).stdout
        places = {kind: int(place) for kind, place in re.findall(r"El Torito boot img :\s+\d+\s+(\S+).*\s(\d+)$", listed, re.M)}
    return {"platforms": sorted(entries), "uefiIsPartition": entries["uefi"]["sector"] * 2048 == part["start"],
            "biosIsLoader": entries["bios"]["sector"] * 2048 == loader["start"],
            "xorriso": places == {"BIOS": entries["bios"]["sector"], "UEFI": entries["uefi"]["sector"]}, "entries": entries,
            "loaders": {name: route["loader"]["asset"] for name, route in routes.items()}}


@catalog.contrasting("Let the entry for UEFI name the place of the BIOS loader.", expected="Flag the firmware-entry mismatch.",
                     require={"refused": one("unknown-loader", "/catalog", UEFI, "/boot/syslinux/isolinux.bin"), "bios": "resolved"},
                     inputs=INPUTS)
def entry_to_bios_loader(work):
    with real_medium(work) as iso:
        sector = next(item["sector"] for item in iso_layout.boot_catalog(iso) if item["platform"] == "bios")
        patch(iso, catalog_place(iso) + 96 + 8, sector.to_bytes(4, "little"))
        opened = boot_path.Medium.open(iso)
        loader = boot_path.bios_route(opened, row(work, BIOS))[0]
        return {"refused": evidence.refusals(lambda: review(work, iso)), "entry": opened.catalog[1],
                "bios": boot_path.transport(opened, row(work, BIOS), loader, "optical", policy(work))["status"]}


# --- OSB-237: the entry of the UEFI loader ---------------------------------------------------------------------

stanza = ticket("OSB-237", "UEFI configuration comparison", MEDIUM, STATIC)


def identity_of(work: Path, lock_digest: str) -> str:
    """The identity that the build gives a medium, from a record with this lock."""
    return plans.derive({"lock": lock_digest, "profile": sha256(b"profile")}, 1797292800)["identity"]


@stanza.reference("Resolve the values of the profile's UEFI entry on a medium of one candidate.",
                  expected="All values match the selected tuple and shared media.",
                  require={"kernel": f"/{BOOT}/vmlinuz-linux", "initramfs": [f"/{BOOT}/initramfs-linux.img"], "root": SAME_ROOT,
                           "identity": True, "image": IMAGE, "consoles": ["tty0", "ttyS0,115200"], "shared": True}, inputs=INPUTS)
def values_of_the_entry(work):
    identity = identity_of(work, sha256(b"first lock"))
    with real_medium(work, identity=identity, medium=identity) as iso:
        volume, report = contents.identity_of(contents.volume(iso)), review(work, iso)
    entry, = report["routes"][UEFI]["entries"]
    return {"kernel": entry["kernel"]["path"], "initramfs": [item["path"] for item in entry["initramfs"]], "root": entry["root"],
            "identity": entry["medium"] == volume == identity, "image": entry["image"], "consoles": entry["consoles"],
            "shared": entry["kernel"]["digest"] == report["shared"]["kernel"] and entry["root"] == report["shared"]["root"],
            "entry": entry}


@stanza.contrasting("Change the lock of the candidate, and keep the UEFI entry of the candidate before.",
                    expected="Reject the stale UEFI configuration.",
                    require={"changed": True, "refused": [["unapproved-option", "/entries/01-ferox.conf", UEFI]],
                             "alone": [["stale-identity", "/entries/01-ferox.conf", UEFI]]}, inputs=INPUTS)
def entry_of_earlier_candidate(work):
    before, now = (identity_of(work, sha256(text)) for text in (b"first lock", b"second lock"))

    def keep(esp):
        (esp / "loader/entries/01-ferox.conf").write_text(filled(work, "01-ferox.conf", before))
    with real_medium(work, untouched, keep, identity=now, medium=now) as iso:
        opened, uefi = boot_path.Medium.open(iso), row(work, UEFI)
        _, entries, content, _ = boot_path.uefi_route(opened, uefi)
        alone = evidence.refusals(lambda: boot_path.resolve(opened, uefi, entries[0], content))
        found = evidence.refusals(lambda: review(work, iso))
    return {"changed": before != now, "refused": [[item["code"], item["path"], item["subject"]] for item in found],
            "alone": [[item["code"], item["path"], item["subject"]] for item in alone], "identities": [before, now]}


# --- OSB-238: the partition, read back --------------------------------------------------------------------------------

read_back = ticket("OSB-238", "UEFI image read-back", MEDIUM, "mcopy of mtools extracts the partition's files as the second reader.")


def read_medium(work: Path, spoil=lambda iso, start: None) -> dict:
    with real_medium(work) as iso:
        layout = contents.read_layout((work / "media-layout.json").read_bytes())
        disc, esp = plans.tree(work / "disc"), plans.tree(work / "esp")
        index = plans.index(layout, disc, esp, IDENTITY)
        start = next(item["start"] for item in iso_layout.inspect(iso)["partitions"] if item["efiSystem"])
        spoil(iso, start)
        result = {}
        result["refused"] = evidence.refusals(lambda: result.update(files=plans.compare_index(index, iso, disc, work / "esp.img")))
        (work / "out").mkdir()
        subprocess.run(["mcopy", "-s", "-Q", "-i", f"{iso}@@{start}", "::*", work / "out"], check=True)
        result["mcopy"] = {name: contents.file_digest(path) for name, path in plans.tree(work / "out").items()}
        shutil.rmtree(work / "out")
        return result | {"planned": index["files"]}


@read_back.reference("Extract the EFI partition from the finished ISO, and compare each file with the plan.",
                     expected="Read back the correct binary and referenced common payload.",
                     require={"refused": [], "loader": True, "sharedKernel": True, "sharedInitramfs": True, "mcopy": True},
                     inputs=(*INPUTS, LAYOUT))
def partition_of_finished_iso(work):
    result = read_medium(work)
    files = result.get("files", {})
    return {"refused": result["refused"], "loader": files.get("partition/EFI/BOOT/BOOTx64.EFI") == sha256(packaged_loaders().uefi),
            **{key: files.get(f"partition/{BOOT}/{name}", "") == files.get(f"/{BOOT}/{name}") for key, name in (
                ("sharedKernel", "vmlinuz-linux"), ("sharedInitramfs", "initramfs-linux.img"))},
            "mcopy": {f"partition{name}": digest for name, digest in result["mcopy"].items()}
            == {name: digest for name, digest in files.items() if name.startswith("partition/")},
            "files": {name: digest for name, digest in files.items() if name.startswith("partition/")}}


@read_back.contrasting("Change only the loader inside the partition of the finished ISO.",
                       expected="Detect divergence from the planned loader digest.",
                       require={"refused": [["other-payload", "/partition"], ["other-payload", "partition/EFI/BOOT/BOOTx64.EFI"]],
                                "mcopy": ["/EFI/BOOT/BOOTx64.EFI"]}, inputs=(*INPUTS, LAYOUT))
def replaced_loader(work):
    def spoil(iso, start):
        fat = boot_path.fat_of(iso, start)
        place, _ = fat.extents(fat.files[FALLBACK][0])[0]
        patch(iso, start + place + 1024, b"another program")
    result = read_medium(work, spoil)
    return {"refused": [[item["code"], item["path"]] for item in result["refused"]],
            "mcopy": [name for name, digest in result["mcopy"].items() if result["planned"][f"partition{name}"] != digest],
            "planned": result["planned"]["partition/EFI/BOOT/BOOTx64.EFI"], "found": result["mcopy"]["/EFI/BOOT/BOOTx64.EFI"]}


# --- OSB-239: what is generated in the partition ---------------------------------------------------------------------------

stable = ticket("OSB-239", "EFI metadata reproducibility report", MEDIUM,
                "Two directories on one computer. The image workflow compares the partitions of two whole builds on two computers.")


def two_partitions(work: Path, serials=(None, None)) -> dict:
    images = []
    for number, serial in enumerate(serials):
        place = work / f"root-{number}"
        for name, data in sorted({"EFI/BOOT/BOOTx64.EFI": packaged_loaders().uefi, "loader/loader.conf": b"timeout 3\n",
                                  f"{BOOT}/vmlinuz-linux": b"kernel stand-in" * 9000}.items(), reverse=bool(number)):
            (place / "files" / name).parent.mkdir(parents=True, exist_ok=True)
            (place / "files" / name).write_bytes(data)
            os.utime(place / "files" / name, (1_600_000_000 + number, 1_600_000_000 + number))  # another clock
        images.append(place / "esp.img")
        efi_partition(place / "files", images[-1], serial)
    report = boot_path.compare_partitions(*images)
    report["build"] = evidence.refusals(lambda: plans.partition_inventory(images[0], plans.tree(work / "root-0/files"), EPOCH))
    for number in range(len(serials)):
        shutil.rmtree(work / f"root-{number}")
    return report


@stable.reference("Make the partition twice, in two directories whose files have other times and came in another order.",
                  expected="Compare generated identifiers, timestamps and complete image bytes.",
                  require={"sameBytes": True, "first": None, "sameGenerated": True, "times": ["2026-12-15 00:00:00"], "build": [],
                           "label": "ARCHISO_EFI"}, inputs=(BUILD,))
def two_disposable_roots(work):
    report = two_partitions(work)
    one_, other = report["generated"]
    return {**report, "sameGenerated": one_ == other, "times": one_["times"], "label": one_["label"]}


@stable.contrasting("Give each partition a number of its own, as mkfs.fat does without a fixed time.",
                    expected="Locate the first differing field and retain both byte digests.",
                    require={"sameBytes": False, "field": "volume serial number", "values": ["01ef00aa", "02ef00aa"], "digests": 2,
                             "build": one("unfixed-metadata", "/partition/serial", "serial")},
                    inputs=(BUILD,))
def random_serial_number(work):
    report = two_partitions(work, ("aa00ef01", "aa00ef02"))
    return {"sameBytes": report["sameBytes"], "field": report["first"]["field"], "values": report["first"]["values"],
            "digests": len(set(report["digests"])), "build": report["build"], "report": report}


# --- OSB-240 to OSB-242: both ways lead to one payload ------------------------------------------------------------------------

payload = ticket("OSB-240", "Cross-loader payload comparison", MEDIUM, STATIC)


@payload.reference("Resolve both ways to the bytes of the kernel, the initramfs and the root.",
                   expected="The paths agree on the kernel, initial archive and base identities.",
                   require={"kernels": 1, "initramfs": 1, "roots": [[SAME_ROOT, sha256(ROOT)]], "sameRoot": True}, inputs=INPUTS)
def same_content(work):
    with real_medium(work) as iso:
        report = review(work, iso)
    entries = {name: route["entries"][0] for name, route in report["routes"].items()}
    return {"kernels": len({entry["kernel"]["digest"] for entry in entries.values()}),
            "initramfs": len({item["digest"] for entry in entries.values() for item in entry["initramfs"]}),
            "roots": [[item["path"], item["digest"]] for item in report["payload"]["roots"]],
            "sameRoot": len({entry["root"] for entry in entries.values()}) == 1, "entries": entries, "shared": report["shared"]}


@payload.contrasting("Put a root of the same name, with other content, beside the kernel of the UEFI loader.",
                     expected="Report the mismatched digest and reject parity.",
                     require={"refused": one("alternate-root", f"partition{SAME_ROOT}", f"{UEFI} (01-ferox.conf)",
                                             sha256(b"hsqs another root"), sha256(ROOT))}, inputs=INPUTS)
def same_name_other_content(work):
    def add(esp):
        (esp / "ferox/x86_64").mkdir()
        (esp / SAME_ROOT[1:]).write_bytes(b"hsqs another root")
    return {"refused": told(work, untouched, add)}


delta = ticket("OSB-241", "Boot option delta", MEDIUM, "The approved map is image/boot-routes.json; why a setting is there, it says itself.")


@delta.reference("Compare what each loader and each kernel is told with the approved map.",
                 expected="Only reviewed differences remain.",
                 require={"shared": ["archisobasedir", "archisosearchuuid", "console", "ferox.image"],
                          "only": {BIOS: ["DEFAULT", "MENU CLEAR", "MENU TITLE", "SERIAL", "TIMEOUT", "UI"], UEFI: ["default", "timeout"]}},
                 inputs=INPUTS)
def reviewed_differences(work):
    with real_medium(work) as iso:
        options = review(work, iso)["options"]
    return {"shared": sorted(options["shared"]), "only": {name: sorted(items) for name, items in options["only"].items()}, "delta": options}


@delta.contrasting("Let the UEFI entry look for its root in another directory.",
                   expected="Flag the unapproved divergence and affected path.",
                   require={"refused": one("unapproved-option", "/entries/01-ferox.conf", UEFI, "archisobasedir=other")}, inputs=INPUTS)
def other_root_selector(work):
    entry = "loader/entries/01-ferox.conf"
    return {"refused": told(work, untouched, lambda esp: (esp / entry).write_text(
        (esp / entry).read_text().replace("archisobasedir=ferox", "archisobasedir=other")))}


@delta.contrasting("Add a parameter to the BIOS entry alone, and a longer wait to the UEFI loader.",
                   expected="Flag each of them, with the firmware that has it.",
                   require={"refused": one("unapproved-option", "/loader", UEFI, "timeout 9")
                            + one("unapproved-option", "/entries/ferox", BIOS, "nomodeset=")}, inputs=INPUTS)
def stale_parameters(work):
    found = told(work, lambda disc: (disc / "boot/syslinux/syslinux.cfg").write_text(
        filled(work, "syslinux.cfg", IDENTITY).rstrip("\n") + " nomodeset\n"),
        lambda esp: (esp / "loader/loader.conf").write_text((esp / "loader/loader.conf").read_text().replace("timeout 3", "timeout 9")))
    return {"refused": sorted(found, key=lambda item: item["path"], reverse=True)}


@delta.contrasting("Leave the approved lines as they are, and add others: a longer wait and more kernel parameters after the BIOS entry, "
                   "an editor for the UEFI loader and a device tree for its entry.",
                   expected="Flag every line, also where the loader reads it after or inside an entry.",
                   require={"refused": one("unapproved-option", "/entries/01-ferox.conf", UEFI, "devicetree /other.dtb")
                            + one("unapproved-option", "/loader", BIOS, "SYSAPPEND 0x3ffff")
                            + one("unapproved-option", "/loader", BIOS, "TIMEOUT 30", "TIMEOUT 9000")
                            + one("unapproved-option", "/loader", UEFI, "editor yes")}, inputs=INPUTS)
def late_lines(work):
    def add(*lines):
        def change(folder):
            for name, line in lines:
                (folder / name).write_text((folder / name).read_text().rstrip("\n") + f"\n{line}\n")
        return change
    found = told(work, lambda disc: (disc / "boot/syslinux/syslinux.cfg").write_text(
        filled(work, "syslinux.cfg", IDENTITY).rstrip("\n") + "\nSYSAPPEND 0x3ffff\nTIMEOUT 9000\n"),
        add(("loader/loader.conf", "editor yes"), ("loader/entries/01-ferox.conf", "devicetree /other.dtb")))
    return {"refused": sorted(found, key=lambda item: (item["path"], item["subject"], item["related"]))}


single = ticket("OSB-242", "Common payload cardinality report", MEDIUM, STATIC)


@single.reference("List every packed root on the medium and in its partition by content, with the entries that lead to it.",
                  expected="One common base is used by all eligible entries.",
                  require={"base": SAME_ROOT, "count": 1, "entries": [f"{BIOS} (ferox)", f"{UEFI} (01-ferox.conf)"]}, inputs=INPUTS)
def one_base(work):
    with real_medium(work) as iso:
        found = review(work, iso)["payload"]
    return {"base": found["base"], "count": len(found["roots"]), "entries": found["roots"][0]["entries"], "payload": found}


@single.contrasting("Give the UEFI entry a root of its own, for a desktop.",
                    expected="Block the unexpected alternate edition and identify the entry.",
                    require={"refused": one("unapproved-option", "/entries/01-ferox.conf", UEFI, "archisobasedir=desktop")
                             + one("alternate-root", "/desktop/x86_64/airootfs.sfs", f"{UEFI} (01-ferox.conf)",
                                   sha256(b"hsqs desktop root"), sha256(ROOT))}, inputs=INPUTS)
def root_for_one_entry(work):
    def add(disc):
        (disc / "desktop/x86_64").mkdir(parents=True)
        (disc / "desktop/x86_64/airootfs.sfs").write_bytes(b"hsqs desktop root")
    entry = "loader/entries/01-ferox.conf"
    return {"refused": told(work, add, lambda esp: (esp / entry).write_text(
        (esp / entry).read_text().replace("archisobasedir=ferox", "archisobasedir=desktop")))}


@single.contrasting("Leave a second copy of the same root on the medium, which no entry uses.",
                    expected="An accidental copy is refused, too, although its content is right.",
                    require={"refused": [{"code": "duplicate-root", "path": "/old/airootfs.sfs", "subject": None,
                                          "related": [sha256(ROOT), sha256(ROOT)]}]}, inputs=INPUTS)
def unused_copy(work):
    def add(disc):
        (disc / "old").mkdir()
        (disc / "old/airootfs.sfs").write_bytes(ROOT)
    return {"refused": told(work, add)}
