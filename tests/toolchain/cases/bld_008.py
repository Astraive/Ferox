"""BLD-008: what differs between two builders' directories does not reach the image; what matters stays visible."""
import os
import re
import subprocess

import evidence
from ferox_image import inventory, staging
from small_medium import EPOCH, FIXTURE, SESSION, checkout, owners

RECIPE = "image/chroot-build.sh"
CLOCK = {"PATH": "/usr/bin:/usr/sbin", "SOURCE_DATE_EPOCH": str(EPOCH)}

ticket = evidence.Ticket(
    "BLD-008", "Normalized fixture inventories",
    limits=("Three small files stand for the profile. Files of packages are never normalized; OSB-206 compares them with "
            "what their package declares.",))


def build(work, name, **who):
    staging.place(checkout(work, f"checkout-{name}", **who), work / name, owners(work).numbers("root:root"), EPOCH)
    return work / name


@ticket.reference("Place one profile from two checkouts that were made in opposite order, at other times.",
                  expected="The same normalized fixture inventory.",
                  require={"checkoutsDiffer": True, "identical": True, "times": [EPOCH]}, inputs=(FIXTURE, SESSION))
def two_directories(work):
    trees = [build(work, "one"), build(work, "two", owner=2000, mask=0o077, when=EPOCH + 90_000, backwards=True)]
    before = [inventory.take(work / f"checkout-{name}") for name in ("one", "two")]
    rows = [inventory.take(tree) for tree in trees]
    return {"checkoutsDiffer": bool(inventory.differences(*before)), "identical": inventory.encode(rows[0]) == inventory.encode(rows[1]),
            "times": sorted({row["time"] for row in rows[0].values()}), "inventory": rows[0], "identity": inventory.identity(rows[0])}


@ticket.reference("Fill an EFI partition by the recipe's own function, from one directory that was filled in two orders.",
                  expected="The partition keeps the entries by name, not as the build computer's file system gives them.",
                  require={"byName": True, "identical": True}, inputs=(RECIPE,))
def partition_order(work):
    function = re.search(r"^in_order\(\) \{$.*?^\}$", (work / "chroot-build.sh").read_text(), re.M | re.S)[0]
    names = [f"{number:02}.conf" for number in range(24)]
    listed = []
    for name, order in (("one", names), ("two", [*names[1::2], *names[::2]])):
        entries = work / name / "loader/entries"
        entries.mkdir(parents=True)
        for entry in order:
            (entries / entry).write_text(f"title {entry}\n")
        image = work / f"{name}.img"
        subprocess.run(["mkfs.fat", "-C", "-n", "ARCHISO_EFI", image, "2048"], check=True, stdout=subprocess.DEVNULL, env=CLOCK)
        subprocess.run(["bash", "-euc", f'{function}\nin_order -s -i "$@" ::/', "bash", image, work / name / "loader"], check=True,
                       env=CLOCK)
        text = subprocess.run(["mdir", "-b", "-i", image, "::/loader/entries"], check=True, capture_output=True, text=True, env=CLOCK)
        listed.append(([line.rpartition("/")[2] for line in text.stdout.splitlines()], inventory.file_digest(image)))
    for path in work.glob("*.img"):
        path.unlink()
    return {"byName": all(row == names for row, _ in listed), "identical": listed[0][1] == listed[1][1]}


@ticket.contrasting("Copy the loader's files into the partition in another order than that of their names.",
                    expected="The recipe refuses the partition and names the directory.",
                    require={"status": 1, "named": ["/EFI/BOOT"]}, inputs=(RECIPE,))
def other_order(work):
    function = re.search(r"^by_name\(\) \{$.*?^\}$", (work / "chroot-build.sh").read_text(), re.M | re.S)[0]
    boot = work / "work/iso/EFI/BOOT"
    boot.mkdir(parents=True)
    (work / "work/iso/loader").mkdir()
    for name in ("BOOTx64.EFI", "BOOTIA32.EFI"):
        (boot / name).write_text(name)
    image = work / "work/efiboot.img"
    for command in (["mkfs.fat", "-C", image, "2048"], ["mmd", "-i", image, "::/EFI", "::/EFI/BOOT", "::/loader"],
                    ["mcopy", "-i", image, boot / "BOOTx64.EFI", boot / "BOOTIA32.EFI", "::/EFI/BOOT/"]):
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL, env=CLOCK)
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", f"{function}\nby_name"], cwd=work, capture_output=True, text=True, env=CLOCK)
    image.unlink()
    return {"status": result.returncode, "named": re.findall(r"does not list (\S+) by name", result.stderr)}


@ticket.contrasting("Change the content of one file, the owner of a second and the mode of a third.",
                    expected="Meaningful changes are still detected.",
                    require={"differences": [["etc/hostname", "content", ["digest"]], ["usr/bin", "metadata", ["mode"]],
                                             ["usr/bin/tool", "metadata", ["group", "owner"]]]}, inputs=(FIXTURE, SESSION))
def real_changes(work):
    before = inventory.normalized(inventory.take(build(work, "one")), EPOCH)
    tree = build(work, "two")
    (tree / "etc/hostname").write_text("other\n")
    os.chown(tree / "usr/bin/tool", 1000, 1000)
    (tree / "usr/bin").chmod(0o700)
    after = inventory.normalized(inventory.take(tree), EPOCH)
    return {"differences": [[row["path"], row["kind"], sorted(row["fields"])] for row in inventory.differences(before, after)]}
