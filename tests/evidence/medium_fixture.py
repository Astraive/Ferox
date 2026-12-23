"""The files of the medium and of its EFI partition, as stand-ins under the names of the real ones, for the cases about its plan."""
from collections.abc import Callable
from pathlib import Path
import shutil
import tempfile

from ferox_image import contents, medium

LAYOUT = "image/media-layout.json"
ENTRIES = ("image/profile/syslinux/syslinux.cfg", "image/profile/efiboot/loader/entries/01-ferox.conf",
           "image/profile/efiboot/loader/loader.conf")
INPUTS = (LAYOUT, *ENTRIES)
LIMIT = (
    "The loaders, the kernel, the initramfs and the root are short stand-ins; the layout and the boot entries are the image's own. "
    "Every build does the same with the real files, before and after xorriso writes them.")
IDENTITY = "2026-12-15-10-20-30-40"
WORDS = {"%INSTALL_DIR%": "ferox", "%ARCH%": "x86_64", "%ARCHISO_UUID%": IDENTITY}
KERNEL, INITRAMFS = "ferox/boot/x86_64/vmlinuz-linux", "ferox/boot/x86_64/initramfs-linux.img"


class Lab:
    """Use it in a "with" block. The files are outside of the record, which has their names and digests anyway."""

    def __init__(self, work: Path):
        self.work = work
        self.layout = contents.read_layout((work / "media-layout.json").read_bytes())

    def __enter__(self):
        self.root = Path(tempfile.mkdtemp(prefix="ferox-medium-"))
        entry = {name: self.filled(name) for name in ("syslinux.cfg", "01-ferox.conf", "loader.conf")}
        both = {
            "EFI/BOOT/BOOTx64.EFI": "UEFI loader", "EFI/BOOT/BOOTIA32.EFI": "32-bit UEFI loader", KERNEL: "kernel",
            INITRAMFS: "initramfs", "loader/loader.conf": entry["loader.conf"],
            "loader/entries/01-ferox.conf": entry["01-ferox.conf"]
        }
        medium_only = {name: name for pattern in (*self.layout["boot"], *self.layout["records"], self.layout["root"]["path"])
                       if (name := pattern.lstrip("/").replace("*", "a")) not in both and not name.endswith("boot.cat")}
        medium_only |= {"boot/syslinux/syslinux.cfg": entry["syslinux.cfg"], f"boot/{IDENTITY}.uuid": ""}
        medium_only.pop("boot/a.uuid")
        self.write("tree", {**both, **medium_only})
        self.write("partition", both)
        return self

    def __exit__(self, *arguments):
        shutil.rmtree(self.root)

    def filled(self, name: str) -> str:
        text = (self.work / name).read_text(encoding="utf-8")
        for word, value in WORDS.items():
            text = text.replace(word, value)
        return text

    def write(self, place: str, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.root / place / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    @property
    def tree(self) -> dict[str, Path]:
        return medium.tree(self.root / "tree")

    @property
    def partition(self) -> dict[str, Path]:
        return medium.tree(self.root / "partition")

    def assets(self) -> dict[str, dict]:
        return medium.asset_map(self.layout, self.tree, self.partition)

    def index(self) -> dict:
        return medium.index(self.layout, self.tree, self.partition, IDENTITY)


def with_lab(work: Path, action: Callable[[Lab], dict]) -> dict:
    with Lab(work) as lab:
        return action(lab)
