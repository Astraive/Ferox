"""Two builds of the small medium in job directories of their own, with receipts of the real form, for the cases that compare builds."""
from collections.abc import Callable
from pathlib import Path
import gzip
import json
import os
import shutil

import evidence
from ferox_image import contents
from ferox_image.documents import canonical_bytes, sha256
from small_medium import EPOCH, FIXTURE, describe, unchanged

INPUTS = (FIXTURE,)
LIMIT = ("Small media with stand-ins for the kernel, the initramfs, the loaders and the packages, made with the packer and the writer of the "
         "real build. The image workflow compares two whole images with the same code.")
KERNEL, INITRAMFS = "/boot/vmlinuz-small", "/boot/initramfs-small.img"
TOOLS = {"mksquashfs": "squashfs-tools", "xorriso": "libisoburn"}


def archive(members: dict[str, bytes], time: int = EPOCH) -> bytes:
    """An initial archive as the kernel reads one."""
    data = b""
    for number, (name, content) in enumerate((*members.items(), ("TRAILER!!!", b"")), 1):
        fields = (number, 0o100644, 0, 0, 1, time, len(content), 0, 0, 0, 0, len(name) + 1, 0)
        head = b"070701" + b"".join(b"%08X" % field for field in fields) + name.encode() + b"\0"
        data += head + b"\0" * (-len(head) % 4) + content + b"\0" * (-len(content) % 4)
    return data


class Job:
    """One build. `place` is its directory below the case's own, so two jobs never share a path."""

    def __init__(self, work: Path, place: str, tools: dict[str, str] | None = None):
        self.name, self.directory, self.tools = place, work / place, TOOLS | (tools or {})
        shutil.copytree(work / "small-medium", self.directory / "small-medium")
        path = self.directory / "small-medium/media-layout.json"
        layout = json.loads(path.read_bytes())
        layout["boot"] |= {KERNEL: {"use": "The kernel.", "owner": "linux", "consumer": "the loaders"},
                           INITRAMFS: {"use": "The initial archive.", "owner": "mkinitcpio", "consumer": "the loaders"}}
        path.write_text(json.dumps(layout))

    def build(self, change_root: Callable = unchanged, members: dict[str, bytes] | None = None, keep: Callable = unchanged, **options) -> dict:
        """The contents of the finished medium. `keep` sees the medium before it is deleted and may still change it."""
        def add(tree: Path) -> None:
            (tree / KERNEL[1:]).write_bytes(b"a stand-in for the kernel\n")
            (tree / INITRAMFS[1:]).write_bytes(gzip.compress(archive(
                {"init": b"#!/bin/sh\n", "etc/modules": b"loop\n"} | (members or {})), mtime=0))
        self.contents = describe(self.directory, add, change_root=change_root, finished=keep, **options)
        self.contents["ledger"] = {"paths": {path: self.origin(path) for path in self.contents["root"]["paths"]}}
        image = self.contents["image"]
        parts = {"lock": sha256(b"small lock"), "recipe": sha256(b"small recipe")}
        self.receipt = {
            "kind": "ferox-image-build", "schemaVersion": 2, "finishedAt": "2026-01-02T00:00:00Z", "sourceDateEpoch": EPOCH,
            "build": {"id": sha256(self.name.encode())[7:39], "job": sha256(canonical_bytes(parts)), "components": parts, "resumed": False,
                      "root": sha256(canonical_bytes(self.tools))},
            "source": {"revision": "0" * 40, "modified": False}, "inputs": {"lock": {"identity": parts["lock"]}, "objects": {"fromStore": 0}},
            "image": {"filename": image["filename"], "sha256": image["digest"].partition(":")[2], "sizeBytes": image["bytes"]},
            "tools": {"host": {"tar": "small"}, "buildRoot": self.tools}
        }
        shutil.rmtree(self.directory)
        return self.receipt

    @staticmethod
    def origin(path: str) -> dict:
        """As image/root-files.json does it: what the profile has, and what a step of the build wrote."""
        return {"by": "build", "producer": "the fixture's hook"} if path.startswith("usr/lib/") else {"by": "profile"}


def compared(*jobs: Job) -> dict:
    first, second = jobs
    return contents.compare(first.contents, second.contents, (first.receipt, second.receipt))


def write(root: Path, name: str, data: bytes) -> None:
    """A file that a step of the build wrote."""
    path = root / name
    for parent in reversed([item for item in path.parents if item != root and root in item.parents and not item.exists()]):
        parent.mkdir()
    path.write_bytes(data)
    for item in (path, *path.parents):
        if item == root:
            break
        item.chmod(0o755 if item.is_dir() else 0o644)
        os.utime(item, (EPOCH, EPOCH))


def save(work: Path, name: str, value: dict) -> None:
    """Keep a receipt of a job in the record, by its digest."""
    (work / name).write_text(evidence.spell(value), encoding="utf-8")
