"""Run tests/boot/boot_test.py with a stand-in for QEMU, and keep what is the same on every computer."""
from collections.abc import Callable
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest import mock

import evidence

sys.path.insert(0, str(evidence.ROOT / "tests/boot"))

import boot_test  # noqa: E402
import serial_vm  # noqa: E402

LIVE = "live-root 0a1b2c3d.1"
CONSOLE = (  # a start of the image, with one line for each stage
    "ISOLINUX 6.04  Copyright", "[    0.000000] Linux version 0.0.0 (stand-in)", "[    0.512000] Run /init as init process",
    f"{LIVE} medium: opened /dev/sr0, the same as selected", f"{LIVE} root: changes go to memory, 1G of memory over /run/archiso/airootfs",
    f"{LIVE} handover: to /sbin/init of the root /dev/loop0", f"{LIVE} started", "Welcome to Ferox Linux!",
    "[  OK  ] Reached target Multi-User System.")
ROUTE = "Booting from DVD/CD...\n"
FACTS = {boot_test.GUEST_FACTS[name]: text for name, text in {
    "osRelease": "ID=ferox", "systemState": "running", "failedUnits": "", "screen": "[live@ferox ~]$",
    "links": "lo UNKNOWN 00:00:00:00:00:00 <LOOPBACK,UP,LOWER_UP>", "defaultTarget": "multi-user.target", "choices": "",
    "cmdline": "ferox.image=stand-in", "kernel": "0.0.0", "firmware": "bios"}.items()}
HEALTHY = {"firmwareLog": ROUTE, "console": CONSOLE, "shell": True, "facts": FACTS}


class Run:
    """One run of the boot test. Everything that it writes is outside of the record."""

    def __init__(self, iso: Path, scene: dict = HEALTHY, *options: str, firmware: str = "bios", accel: str = "tcg", kind: str = "image",
                 firmware_files: bool = True, meanwhile: Callable[[], object] | None = None):
        self.root = Path(tempfile.mkdtemp(prefix="ferox-harness-"))
        try:
            self.start(iso, scene, options, firmware, accel, kind, firmware_files, meanwhile)
        finally:
            shutil.rmtree(self.root)

    def start(self, iso, scene, options, firmware, accel, kind, firmware_files, meanwhile):
        program, out = self.root / "bin/qemu-system-x86_64", self.root / "out"
        program.parent.mkdir()
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{evidence.HERE}/stand_in_qemu.py" "$@"\n')
        program.chmod(0o755)
        (self.root / "scene.json").write_text(json.dumps(scene))
        files = [self.root / name for name in ("bios.bin", "code.fd", "vars.fd")]
        for path in files if firmware_files else ():
            path.write_bytes(b"stand-in for firmware")
        launched = []
        started = serial_vm.subprocess.Popen

        def launch(command, **settings):
            if str(program) in map(str, command[:1]):
                launched.append(command)
            return started(command, **settings)

        environment = {"PATH": f"{program.parent}:{os.environ['PATH']}", "FEROX_STAND_IN": str(self.root / "scene.json")}
        observe, settle = boot_test.observe, serial_vm.SerialChannel.settle

        def watched(run, args, record):
            if meanwhile:
                meanwhile()
            return observe(run, args, record)

        def quicker(channel, quiet=0.3, limit=5):
            settle(channel, quiet / 20, limit)  # the stand-in writes everything at once

        with mock.patch.dict(os.environ, environment), mock.patch.object(serial_vm.SerialChannel, "settle", quicker), mock.patch.object(serial_vm, "SEABIOS", (str(files[0]),)), \
                mock.patch.object(serial_vm, "OVMF", ((str(files[1]), str(files[2])),)), \
                mock.patch.object(serial_vm.subprocess, "Popen", launch), mock.patch.object(boot_test.signal, "signal"), \
                mock.patch.object(boot_test, "observe", watched), contextlib.redirect_stdout(io.StringIO()):
            self.status = boot_test.main(["--iso", str(iso), "--firmware", firmware, "--accel", accel, "--out", str(out),
                                          "--subject-kind", kind, *options])
        self.started = len(launched)
        self.receipt, self.facts, self.diagnostic = (json.loads((out / name).read_text(encoding="utf-8")) for name in (
            "receipt.json", "facts.json", "diagnostic.json"))
        trace = out / "transcript.jsonl"
        self.trace = trace.read_bytes() if trace.exists() else None
        self.left = sorted(path.name for path in out.iterdir() if path.name not in (
            "receipt.json", "facts.json", "diagnostic.json", "transcript.jsonl", "trace.txt", "trace-index.json", "lifecycle.json", "serial.raw",
            "serial.log", "firmware-debug.log", "qemu.log", "qemu-command.json"))

    @property
    def verdict(self) -> str:
        return self.receipt["observation"]["verdict"]

    @property
    def classification(self) -> dict:
        """Without times."""
        return timeless(self.diagnostic["classification"])

    @property
    def lifecycle(self) -> list[dict]:
        return timeless(self.facts["lifecycle"])

    def short(self) -> dict:
        found = self.classification
        return {"verdict": self.verdict, "machinesStarted": self.started, **{name: found[name] for name in (
            "outcome", "cause", "lastConfirmed", "nextUnknown")}}


def timeless(value):
    if isinstance(value, dict):
        return {name: timeless(item) for name, item in value.items() if name != "seconds"}
    return [timeless(item) for item in value] if isinstance(value, list) else value
