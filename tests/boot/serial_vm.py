"""Run one QEMU guest and hold a conversation with it over its serial console.

    with SerialVM(iso="ferox.iso", firmware="uefi", accel="kvm", out_dir="out") as vm:
        vm.challenge(PROMPT, 300)                       # prove an interactive shell
        status, output = vm.run("uname -r", PROMPT)
        vm.send("poweroff\r")
        vm.wait_exit(120)

`out_dir` receives transcript.jsonl (every RX/TX event in order, timed from launch, and at last why the capture ended;
trace_view.py makes it readable),
serial.raw (exact RX bytes), serial.log (the cleaned text that patterns see),
firmware-debug.log, qemu.log, qemu-command.json and lifecycle.json (what became of the machine, step by step).
"""

import base64
from bisect import bisect_left
import codecs
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import struct
import subprocess
import threading
import time
import uuid

import launch_plan
from launch_plan import Refusal

CONSOLE = "ttyS0,115200n8"
CAPTURE_LOST, MACHINE_LOST = "capture lost", "machine lost"  # how the end of a trace begins when it says nothing about the guest
ROOT_PROMPT = r"\[root@ferox [^\]]*\]# "
LIVE_PROMPT = r"\[live@ferox [^\]]*\]\$ "  # the live session's ordinary user

SEABIOS = ("/usr/share/seabios/bios-256k.bin", "/usr/share/qemu/bios-256k.bin")
# Builds without Secure Boot support, each with its own empty variable store.
OVMF = (
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
)


# A US keyboard: QEMU's names of the plain keys, and the plain key below each shifted character.
KEYS = {char: char for char in "abcdefghijklmnopqrstuvwxyz0123456789"} | {
    " ": "spc", "\n": "ret", "-": "minus", "=": "equal", "[": "bracket_left", "]": "bracket_right", "\\": "backslash",
    ";": "semicolon", "'": "apostrophe", "`": "grave_accent", ",": "comma", ".": "dot", "/": "slash"}
SHIFTED = {char.upper(): char for char in "abcdefghijklmnopqrstuvwxyz"} | dict(
    zip('!@#$%^&*()_+{}|:"~<>?', "1234567890-=[]\\;'`,./"))


class VMUnavailable(Exception):
    """QEMU, its firmware or the requested accelerator is missing: nothing was booted."""


class AcceleratorMismatch(Exception):
    """QEMU started with another accelerator than the one requested."""


class LaunchRefused(VMUnavailable):
    """The machine would have a device that no test may give it: nothing was booted."""


class SerialTimeout(Exception):
    """The expected text did not arrive in time."""


class SerialClosed(SerialTimeout):
    """QEMU went away, so the expected text can no longer arrive."""


class CaptureLost(SerialClosed):
    """Only the console connection went away. The guest was still running, so nothing is known about it from here on."""


@dataclass(frozen=True)
class Disk:
    """A raw image and the way it is connected. A plain path stands for the first way, with sectors of 512 bytes."""

    path: Path
    connection: str = "virtio"  # one of CONNECTIONS
    sector: int = 512


# The device of each connection, and the controller that it needs.
CONNECTIONS = {"virtio": ("virtio-blk-pci", None), "nvme": ("nvme", None), "sata": ("ide-hd", "ich9-ahci"),
               "usb": ("usb-storage", None)}


@dataclass(frozen=True)
class Challenge:
    """One answered shell challenge. Times are seconds since launch."""

    nonce: str
    command: str
    expected: str
    attempts: int
    prompt_at: float
    sent_at: float
    answered_at: float


class TerminalText:
    """Turn a terminal byte stream into plain lines, whatever the chunk boundaries.

    Escape sequences are dropped: colours, bracketed paste, OSC context marks and the
    size/capability queries systemd sends. The queries are never answered, because a late
    answer would be read as typed input; every sender has its own timeout. CR LF becomes LF,
    and a lone CR also ends the line, since it moves to column 0. The mark of a byte that could
    not be decoded is always kept, also from inside a sequence.
    """

    def __init__(self):
        self._decode = codecs.getincrementaldecoder("utf-8")("replace").decode
        self._state = "text"
        self._cr = False

    def feed(self, data):
        out = []
        for char in self._decode(data):
            self._char(char, out)
        return "".join(out)

    def _char(self, char, out):
        state = self._state
        if char == "\ufffd" and state != "text":
            out.append(char)
            return
        if state == "string-escape":
            if char == "\\":
                self._state = "text"
                return
            state = "escape"
        if state == "string":
            if char == "\x1b":
                self._state = "string-escape"
                return
            if char == "\x07":
                self._state = "text"
                return
            if char not in "\r\n":
                return
            # A string cut off by other output must not swallow the rest of the boot.
        elif state == "csi":
            if " " <= char <= "?":
                return
            if "@" <= char <= "~":
                self._state = "text"
                if char in "Hf":  # cursor jump: the next text is elsewhere on screen
                    out.append("\n")
                return
        elif state == "escape":
            if char == "[":
                self._state = "csi"
                return
            if char in "]PX^_":
                self._state = "string"
                return
            if " " <= char <= "/":
                self._state = "escape"
                return
            if "0" <= char <= "~":
                self._state = "text"
                return
        self._state = "text"
        if char == "\x1b":
            self._state = "escape"
        elif char == "\r":
            self._cr = True
        elif char == "\n" or char == "\t" or (char >= " " and char != "\x7f"):
            if self._cr and char != "\n":
                out.append("\n")
            self._cr = False
            out.append(char)


class SerialChannel:
    """Timestamped RX/TX record of one connected console socket, with pattern matching."""

    def __init__(self, sock, out_dir, started=None):
        self.session = uuid.uuid4().hex
        self.started = time.monotonic() if started is None else started
        self._sock = sock
        self._terminal = TerminalText()
        self._text = ""
        self._pieces = []
        self._ends = []  # text length after each RX event ...
        self._times = []  # ... and when that event arrived
        self._length = 0
        self._pos = 0
        self._last_rx = self.started
        self._closed = False
        self._closed_at = None  # by the computer's clock, which QEMU's events have, too
        self._changed = threading.Condition()
        out_dir = Path(out_dir)
        self._trace = (out_dir / "transcript.jsonl").open("w", encoding="utf-8")
        self._raw = (out_dir / "serial.raw").open("wb")
        self._log = (out_dir / "serial.log").open("w", encoding="utf-8")
        # A thread drains the console all the time: a full socket would stall the guest,
        # and arrival times must not depend on when the test looks.
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _record(self, now, direction, content):
        event = {"t": round(now - self.started, 3), "session": self.session,
                 "console": CONSOLE, "direction": direction, "content": content}
        self._trace.write(json.dumps(event) + "\n")
        self._trace.flush()

    def _read(self):
        while True:
            try:
                data = self._sock.recv(65536)
            except OSError:
                data = b""
            now = time.monotonic()
            with self._changed:
                if not data:
                    self._closed, self._closed_at = True, time.time()
                    self._changed.notify_all()
                    return
                text = self._terminal.feed(data)
                self._raw.write(data)
                self._raw.flush()
                self._log.write(text)
                self._log.flush()
                self._record(now, "rx", data.decode("utf-8", "surrogateescape"))  # keeps every byte
                self._last_rx = now
                if text:
                    self._pieces.append(text)
                    self._length += len(text)
                    self._ends.append(self._length)
                    self._times.append(now)
                self._changed.notify_all()
            time.sleep(0.01)  # let the guest's 16-byte bursts add up to larger events

    def note(self, content):
        """Put a remark of the test itself in the trace."""
        with self._changed:
            self._record(time.monotonic(), "note", content)

    def close(self, reason="closed"):
        """End the capture. Its last record says why, so that a trace which was cut off can be told from a whole one."""
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._reader.join(5)
        self._sock.close()
        with self._changed:
            self._record(time.monotonic(), "end", reason)
            for stream in (self._trace, self._raw, self._log):
                stream.close()

    def elapsed(self):
        return time.monotonic() - self.started

    def text(self):
        """All cleaned console text so far."""
        with self._changed:
            return self._merge()

    def _merge(self):
        if self._pieces:
            self._text += "".join(self._pieces)
            self._pieces.clear()
        return self._text

    def observed_at(self, match):
        """Seconds from launch until the last character of a match had arrived."""
        return self._times[bisect_left(self._ends, match.end())] - self.started

    def expect(self, pattern, timeout, consume=True):
        """Return the first match in console text not consumed yet, else raise SerialTimeout.

        `^` and `$` match at lines. `$` also matches at the end of what has arrived so far,
        so end a pattern with `\\n` when the whole line matters. Text that arrives at or after
        the deadline never counts. With consume=False the next expect() starts here again.
        """
        regex = re.compile(pattern, re.MULTILINE)
        deadline = time.monotonic() + timeout
        with self._changed:
            while True:
                match = regex.search(self._merge(), self._pos)
                if match and match.end() > 0 and self.observed_at(match) >= deadline - self.started:
                    match = None
                if match:
                    if consume:
                        self._pos = match.end()
                    return match
                remaining = deadline - time.monotonic()
                if self._closed:
                    raise self._gone(f"console closed while waiting for {pattern!r}; {self.tail()}")
                if remaining <= 0:
                    raise SerialTimeout(f"no {pattern!r} within {timeout:.0f} s; {self.tail()}")
                self._changed.wait(remaining)

    def tail(self):
        """The last few lines, for error messages."""
        lines = [line for line in self._merge()[-2000:].splitlines() if line.strip()]
        return "last output:\n" + "\n".join(lines[-12:])

    def send(self, text, secret=False):
        """Type text. No newline is added; end a line with "\\r", as a terminal does."""
        with self._changed:
            self._record(time.monotonic(), "tx", "<redacted>" if secret else text)
        try:
            self._sock.sendall(text.encode())
        except OSError as error:
            raise self._gone(f"console closed while typing: {error}") from error

    def _gone(self, message):
        """The error for a console that closed. A bare channel knows nothing about what is behind it."""
        return SerialClosed(message)

    def settle(self, quiet=0.3, limit=5):
        """Wait until the console has been silent for a moment, at most `limit` seconds."""
        end = time.monotonic() + limit
        while (now := time.monotonic()) < end and not self._closed:
            if now - self._last_rx >= quiet:
                return
            time.sleep(0.05)

    def challenge(self, prompt_regex, timeout, attempts=3):
        """Prove an interactive shell: prompt, then a fresh command, then its exact answer line.

        The answer is not a substring of the command, so an echo cannot satisfy it. Kernel
        messages share the console and may split an answer; then the question is asked again,
        after a new prompt and with a new nonce, inside the same timeout.
        """
        deadline = time.monotonic() + timeout
        for attempt in range(1, attempts + 1):
            prompt = self.expect(prompt_regex, deadline - time.monotonic())
            self.settle(limit=min(5, deadline - time.monotonic()))
            nonce = secrets.token_hex(8)
            a, b = (secrets.randbelow(90) + 10 for _ in range(2))
            command = rf"""printf 'FEROX-%s:%s\n' '{nonce}' "$(({a} * {b}))" """.rstrip()
            expected = f"FEROX-{nonce}:{a * b}"
            sent_at = self.elapsed()
            with self._changed:
                self._pos = self._length  # nothing received before the question can answer it
            self.send(command + "\r")
            wait = (deadline - time.monotonic()) / (attempts - attempt + 1)
            try:
                answer = self.expect(f"^{re.escape(expected)}\n", wait)
            except SerialClosed:
                raise
            except SerialTimeout:
                if attempt == attempts:
                    raise
                self.note(f"challenge {attempt} unanswered; asking again with a new nonce")
                self.send("\r")
                continue
            self.answered()
            return Challenge(nonce, command, expected, attempt, self.observed_at(prompt),
                             sent_at, self.observed_at(answer))

    def answered(self):
        """A shell has answered. A machine keeps that as a step of its life."""

    def run(self, command, prompt_regex=ROOT_PROMPT, timeout=60):
        """Run a command in the shell that is waiting at its prompt; return (status, output).

        stderr is included. Kernel messages that land between output lines are removed.
        """
        self.settle()
        tag = secrets.token_hex(4)
        deadline = time.monotonic() + timeout
        self.send(rf"printf '\n<%s\n' {tag}; {{ {command}; }} 2>&1; printf '\n%s:%s>\n' {tag} $?" + "\r")
        self.expect(f"^<{tag}\n", timeout)
        end = self.expect(rf"([\s\S]*?)\n{tag}:(\d+)>\n", deadline - time.monotonic())
        self.expect(prompt_regex, max(5, deadline - time.monotonic()))
        lines = [line for line in end[1].split("\n") if not re.match(r"\[ *\d+\.\d{6}\]", line)]
        return int(end[2]), "\n".join(lines).strip("\n")

    def login(self, user, password, prompt_regex, timeout=120):
        """Log in at a getty and return the match for the shell prompt, left unconsumed."""
        deadline = time.monotonic() + timeout
        self.expect(r"(?<!Last )login: ", timeout)
        self.settle(quiet=1)
        self.send(user + "\r")
        self.expect(r"Passwor[dt]: ", deadline - time.monotonic())
        self.settle()
        self.send(password + "\r", secret=True)
        match = self.expect(rf"(?:{prompt_regex})|(?P<refused>Login incorrect)",
                            deadline - time.monotonic(), consume=False)
        if match["refused"]:
            raise SerialTimeout("the guest refused the login")
        return match


class QMP:
    """The few parts of QEMU's control protocol that this module needs."""

    def __init__(self, sock):
        sock.settimeout(30)
        self._sock = sock
        self._stream = sock.makefile("rwb")
        self.events = []
        self._message()  # greeting
        self.execute("qmp_capabilities")

    def _message(self):
        line = self._stream.readline()
        if not line:
            raise ConnectionError("QEMU closed its control socket")
        return json.loads(line)

    def execute(self, command, **arguments):
        request = {"execute": command, "arguments": arguments}
        self._stream.write(json.dumps(request).encode() + b"\n")
        self._stream.flush()
        while True:
            message = self._message()
            if "return" in message:
                return message["return"]
            if "error" in message:
                raise RuntimeError(f"QMP {command}: {message['error'].get('desc')}")
            self.events.append(message)

    def drain(self):
        """Collect the events left after QEMU has exited."""
        try:
            while True:
                self.events.append(self._message())
        except (OSError, ValueError):
            pass

    def close(self):
        self._stream.close()
        self._sock.close()


def sha256(path):
    with open(path, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _option_path(path):
    # QEMU splits option values at commas; a doubled comma is a literal one.
    return str(path).replace(",", ",,")


def replay_writes(log, image, end=None):
    """Write what QEMU's log of a disk holds to its image: everything, or, with `end`, only what the guest had flushed when the
    log was that long. Returns how many writes were kept and how many were lost.

    The log has the form of the kernel's dm-log-writes: a sector with the header, then for each operation a sector with
    its place, length and kind, followed by the data of a write.
    """
    flush, fua, discard, mark = 1, 2, 4, 8
    entries, durable, place = [], 0, 512
    size = os.path.getsize(log)
    with open(log, "rb") as source, open(image, "r+b") as target:
        while place < (size if end is None else min(size, end)):
            source.seek(place)
            sector, sectors, flags, length = struct.unpack("<QQQQ", source.read(32).ljust(32, b"\0"))
            if not (sectors or flags):
                break  # the rest of the file was only reserved
            place += 512
            entries.append((sector, sectors, flags, place))
            if not flags & (discard | mark):
                place += sectors * 512
            if flags & (flush | fua):
                durable = len(entries)
        kept = entries if end is None else entries[:durable]
        for sector, sectors, flags, data in kept:
            if flags & mark or not sectors:
                continue
            if flags & discard:
                _punch(target, sector * 512, sectors * 512)
                continue
            source.seek(data)
            target.seek(sector * 512)
            for start in range(0, sectors * 512, 1 << 20):
                target.write(source.read(min(1 << 20, sectors * 512 - start)))
    writes = [sum(1 for _, sectors, flags, _ in part if sectors and not flags & (discard | mark)) for part in (kept, entries)]
    return writes[0], writes[1] - writes[0]


def _punch(file, start, length):
    """Turn a part of a file into a hole."""
    file.flush()
    keep_size, punch_hole = 1, 2
    if ctypes.CDLL(None, use_errno=True).fallocate(file.fileno(), keep_size | punch_hole, ctypes.c_int64(start),
                                                   ctypes.c_int64(length)):
        raise OSError(ctypes.get_errno(), "a hole could not be made")


class SerialVM(SerialChannel):
    """A headless x86_64 guest. Use as a context manager; QEMU never outlives it.

    The ISO is read-only optical media and boots first. Disks are raw images on virtio
    (/dev/vda, /dev/vdb, ... with serial numbers ferox-disk0, ferox-disk1, ...). The guest has
    no network card unless `network` is true. A guest reboot ends the VM, like a power-off;
    `exit_reason` tells them apart after wait_exit(). `credentials` are systemd system credentials,
    handed over by the machine: they change what one boot starts, and leave the ISO as it is.
    The console is connected to the first serial port, to the second one with serial_port=2, or, with
    None, to nothing: the machine has no serial port then, and only the keyboard and the disks remain.

    With `kernel`, QEMU loads that file, `initramfs` and the command line `append` itself, and no boot
    loader runs. That tests the first programs, never the way a firmware starts the ISO. `usb` attaches
    the ISO as a USB drive instead of an optical disc, and `usb_drive` attaches another image as one. Writes to a USB drive
    go to a temporary file, or with `usb_writes` to the file itself: then give it a copy. `later` is an image that
    plug_medium() attaches as a USB drive while the guest runs.

    An entry of `disks` is a path or a Disk. With `lossy`, the images stay as they are until the machine ends: the guest writes to
    a file beside them, and each write and flush is logged. Then the images get what a real disk would have. After an
    ordinary end that is everything. After cut_power() it is only what the guest had flushed: a disk may lose the rest.
    fail() makes a disk or the disc return errors from that moment on.

    UEFI starts with an empty variable store each time. With `variables`, a path, it keeps what is in that file, as a computer
    does, and the caller removes the file.
    """

    def __init__(self, iso=None, disks=(), firmware="bios", accel="tcg", memory=2048, smp=2,
                 out_dir=".", network=False, snapshot=False, credentials=None, serial_port=1,
                 kernel=None, initramfs=None, append="", usb=False,
                 usb_drive=None, usb_writes=False, later=None, lossy=False, variables=None):
        if firmware not in ("bios", "uefi") or accel not in ("tcg", "kvm"):
            raise ValueError("firmware must be bios or uefi, accel must be tcg or kvm")
        self.iso = iso
        self.disks = tuple(disk if isinstance(disk, Disk) else Disk(Path(disk)) for disk in disks)
        self.lossy = lossy
        self.variables = variables
        self.firmware = firmware
        self.accel = accel
        self.memory = memory
        self.smp = smp
        self.out_dir = Path(out_dir).resolve()
        self.network = network
        self.snapshot = snapshot  # True: guest writes to the disks are thrown away
        self.credentials = dict(credentials or {})
        self.serial_port = serial_port
        self.kernel = kernel
        self.initramfs = initramfs
        self.append = append
        self.usb = usb
        self.usb_drive = usb_drive
        self.usb_writes = usb_writes
        self.later = later
        self.identity = {}
        self.events = []  # what the test did to the machine, in words, with the time
        self._faults = 0
        self._cut = None  # the length of each log when the power was cut
        self._cut_at = None  # when that was
        self._ended_at = None  # when the guest ended by itself
        self.lost = None  # why nothing is known about the guest from some moment on: the capture or the machine itself was lost
        self.lifecycle = []  # preflight, launch, interaction, shutdown and cleanup, as far as they happened
        self.exit_reason = None
        self._process = None
        self._qmp = None
        self._vars = None

    def _firmware_options(self):
        if self.firmware == "bios":
            image = next((path for path in SEABIOS if os.path.exists(path)), None)
            if not image:
                raise VMUnavailable("SeaBIOS image not found")
            self.identity["firmwareFiles"] = {os.path.realpath(image): sha256(image)}
            return ["-bios", image]
        pair = next((pair for pair in OVMF if all(map(os.path.exists, pair))), None)
        if not pair:
            raise VMUnavailable("OVMF code and variable-store template not found")
        self.identity["firmwareFiles"] = {os.path.realpath(path): sha256(path) for path in pair}
        self._vars = Path(self.variables or self.out_dir / "ovmf-vars.fd")
        if not (self.variables and self._vars.exists()):
            shutil.copyfile(pair[1], self._vars)
        return ["-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={_option_path(pair[0])}",
                "-drive", f"if=pflash,unit=1,format=raw,file={_option_path(self._vars)}"]

    def _command(self, qemu, serial_fd, qmp_fd):
        command = [
            qemu, "-nodefaults", "-no-user-config", "-no-reboot", "-S",
            "-machine", launch_plan.MACHINES[self.firmware],
            # Only one accelerator is named, so QEMU exits rather than fall back.
            "-accel", "kvm" if self.accel == "kvm" else "tcg,thread=multi",
            "-cpu", "host" if self.accel == "kvm" else "qemu64",
            "-m", str(self.memory), "-smp", str(self.smp),
            "-display", "none", "-vga", "std",
            "-chardev", f"socket,id=console,fd={serial_fd}",
            *{1: ("-serial", "chardev:console"), 2: ("-serial", "null", "-serial", "chardev:console"),
              None: ("-serial", "none")}[self.serial_port],
            "-chardev", f"socket,id=qmp,fd={qmp_fd}", "-mon", "chardev=qmp,mode=control",
            # SeaBIOS reports the boot route on its debug port, not on the serial console.
            "-chardev", f"file,id=debug,path={_option_path(self.out_dir / 'firmware-debug.log')}",
            "-device", "isa-debugcon,iobase=0x402,chardev=debug",
            *self._firmware_options(),
        ]
        index = 0
        if self.kernel:
            command += ["-kernel", str(self.kernel), "-append", self.append]
            index = 1  # QEMU itself starts the kernel under the first index
        if self.initramfs:
            command += ["-initrd", str(self.initramfs)]
        if self.usb or self.usb_drive or self.later or any(disk.connection == "usb" for disk in self.disks):
            command += ["-device", "qemu-xhci"]
        if self.later:
            command += ["-drive", f"if=none,id=later,snapshot=on,format=raw,file={_option_path(self.later)}"]
        if self.iso:
            kind = ("snapshot=off" if self.usb_writes else "snapshot=on") if self.usb else "media=cdrom,readonly=on"
            command += ["-drive", f"if=none,id=cd0,node-name=medium-0,{kind},format=raw,"
                        f"file={_option_path(self.iso)}",
                        "-device", f"{'usb-storage' if self.usb else 'ide-cd'},id=medium,drive=cd0,bootindex={index}"]
            index += 1
        if self.usb_drive:
            command += ["-drive", f"if=none,id=usb0,snapshot=on,format=raw,file={_option_path(self.usb_drive)}",
                        "-device", "usb-storage,drive=usb0"]
        if any(disk.connection == "sata" for disk in self.disks):
            command += ["-device", f"{CONNECTIONS['sata'][1]},id=sata"]
        for number, disk in enumerate(self.disks):
            device = f"{CONNECTIONS[disk.connection][0]},id=device-disk{number},drive=disk{number}," \
                     f"serial=ferox-disk{number},bootindex={index}"
            if disk.connection == "sata":
                device += f",bus=sata.{number}"
            if disk.sector != 512:
                device += f",logical_block_size={disk.sector},physical_block_size={disk.sector}"
            if self.lossy:
                command += ["-blockdev", json.dumps({
                    "driver": "blklogwrites", "node-name": f"disk{number}", "log-sector-size": 512,
                    "file": {"driver": "qcow2", "discard": "unmap",
                             "file": {"driver": "file", "filename": str(self._overlay(number))}},
                    "log": {"driver": "file", "filename": str(self._writes(number))}})]
            else:
                snapshot = ",snapshot=on" if self.snapshot else ""
                command += ["-drive", f"if=none,id=disk{number},node-name=disk{number}-0,format=raw{snapshot},"
                            f"file={_option_path(disk.path)}"]
            command += ["-device", device]
            index += 1
        for name, value in self.credentials.items():
            encoded = base64.b64encode(value.encode()).decode()
            command += ["-smbios", f"type=11,value=io.systemd.credential.binary:{name}={encoded}"]
        command += (["-nic", "user,model=virtio-net-pci"] if self.network else ["-nic", "none"])
        return command

    def _overlay(self, number):
        return self.out_dir / f"disk{number}.qcow2"

    def _writes(self, number):
        return self.out_dir / f"disk{number}.writes"

    def __enter__(self):
        qemu = shutil.which("qemu-system-x86_64")
        if not qemu:
            raise VMUnavailable("qemu-system-x86_64 not found")
        if self.accel == "kvm" and not os.access("/dev/kvm", os.R_OK | os.W_OK):
            raise VMUnavailable("/dev/kvm is missing or not accessible to this user")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        if self.lossy:
            if not shutil.which("qemu-img"):
                raise VMUnavailable("qemu-img not found")
            for number, disk in enumerate(self.disks):
                subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "raw", "-b", Path(disk.path).resolve(),
                                self._overlay(number)], check=True)
                self._writes(number).write_bytes(b"")
        console, console_guest = socket.socketpair()
        control, control_guest = socket.socketpair()
        with (self.out_dir / "qemu.log").open("wb") as log, console_guest, control_guest:
            try:
                command = self._command(qemu, console_guest.fileno(), control_guest.fileno())
                planned = launch_plan.inspect(command, [
                    *(f"disk{number}" for number in range(len(self.disks))), *(["cd0"] if self.usb_writes else [])], self.network)
            except (Refusal, VMUnavailable) as error:
                for end in (console, control):
                    end.close()
                self._remove_variables()
                if isinstance(error, Refusal):
                    raise LaunchRefused(f"this machine may not start: {error}") from error
                raise
            self._step("preflight", **planned)
            (self.out_dir / "qemu-command.json").write_text(json.dumps(command, indent=2) + "\n")
            started = time.monotonic()
            self._process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                pass_fds=(console_guest.fileno(), control_guest.fileno()))
        super().__init__(console, self.out_dir, started)
        try:
            self._start(control)
        except BaseException:
            self.__exit__()
            raise
        return self

    def _start(self, control):
        try:
            self._qmp = QMP(control)
        except (OSError, ValueError) as error:
            control.close()
            self._process.kill()
            self._process.wait()
            reason = (self.out_dir / "qemu.log").read_text(errors="replace").strip()
            raise VMUnavailable(f"QEMU did not start: {reason or error}") from error
        # The guest is still paused here: identify the machine and what is attached before it runs anything.
        version = self._qmp.execute("query-version")
        kvm = self._qmp.execute("query-kvm")
        self.identity |= {
            "qemu": "{major}.{minor}.{micro}".format(**version["qemu"]),
            "qemuPackage": version["package"],
            "machine": self._qmp.execute("qom-get", path="/machine", property="type")
                       .removesuffix("-machine"),
            "queryKvm": kvm,
            "accelerator": "kvm" if kvm["enabled"] else "tcg",
        }
        if self.identity["accelerator"] != self.accel:
            raise AcceleratorMismatch(f"asked for {self.accel}, QEMU reports {kvm}")
        cards = launch_plan.network_cards(self._qmp.execute("query-pci"))
        self.identity |= {"networkCards": cards, "attached": launch_plan.attached(self._qmp.execute("query-block"))}
        if cards and not self.network:
            raise LaunchRefused(f"QEMU gave the guest a network card: {', '.join(cards)}")
        self._step("launch", machine=self.identity["machine"], accelerator=self.identity["accelerator"],
                   attached=self.identity["attached"], networkCards=cards)
        self._qmp.execute("cont")

    def _step(self, name, **facts):
        self.lifecycle.append({"step": name, **facts})

    def answered(self):
        if not any(step["step"] == "interaction" for step in self.lifecycle):
            self._step("interaction", seconds=round(self.elapsed(), 3))

    def guest_status(self):
        """QEMU's own word for the guest, which does not need the console: running, paused, ..., or None when QEMU has ended."""
        if not self._qmp or self._process.poll() is not None:
            return None
        try:
            return self._qmp.execute("query-status")["status"]
        except (OSError, ValueError, RuntimeError):
            return None

    def _gone(self, message):
        # QEMU closes the console a moment before it ends, so give it time to do so.
        end = time.monotonic() + 3
        while self._process.poll() is None and time.monotonic() < end:
            time.sleep(0.05)
        status = self.guest_status()
        return CaptureLost(f"the capture was lost while the guest was {status}; {message}") if status else SerialClosed(message)

    def lose_capture(self):
        """Break the console connection, and leave the guest alone."""
        self.event("console capture interrupted")
        self._sock.shutdown(socket.SHUT_RDWR)

    def _remove_variables(self):
        if self._vars and not self.variables:
            self._vars.unlink(missing_ok=True)

    def __exit__(self, *_exception):
        status = self.guest_status()
        ended = self._end(status)
        if ended.startswith((CAPTURE_LOST, MACHINE_LOST)):
            self.lost = ended
        self._step("shutdown", by=ended, guest=status)
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(10)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self.close(ended)
        if self._qmp:
            self._qmp.close()
        self._remove_variables()
        if self.lossy:
            for number, disk in enumerate(self.disks):
                self._overlay(number).unlink(missing_ok=True)
                kept, lost = replay_writes(self._writes(number), disk.path, self._cut and self._cut[number])
                self._writes(number).unlink()
                if self._cut:
                    self.events.append(f"disk{number} kept {kept} writes that were flushed, and lost {lost} that were not")
        self._step("cleanup", machineGone=self._process.poll() is not None, left=[
            path.name for path in (*([] if self.variables or not self._vars else [self._vars]),
                                   *(self._overlay(number) for number in range(len(self.disks)) if self.lossy)) if path.exists()])
        (self.out_dir / "lifecycle.json").write_text(json.dumps(self.lifecycle, indent=2) + "\n")

    def _end(self, status):
        """Who ended this start, for the last record of the trace."""
        if self._process.poll() is None:
            return f"{CAPTURE_LOST} while the guest was {status}" if self._closed and status else "stopped by the test"
        reason = self._ended_by()
        by_itself = reason and not reason.startswith("host-")
        if not by_itself and not self._cut_at:
            why = f"QEMU says {reason}" if reason else f"QEMU ended with status {self._process.returncode}"
            return f"{MACHINE_LOST}: {why}, and neither the guest nor the test had asked for it"
        ended, moment = (reason, self._ended_at) if by_itself else ("power cut", self._cut_at)
        # QEMU closes the console after the guest has ended. A console that closed earlier missed the end.
        if moment and self._closed_at and self._closed_at < moment:
            return f"{CAPTURE_LOST} before the end of the guest: {ended}"
        return ended

    def type_on_keyboard(self, text):
        """Type on the machine's own keyboard, which belongs to the console on its screen. A line end is Enter."""
        with self._changed:
            self._record(time.monotonic(), "keyboard", text)
        for char in text:
            keys = [KEYS[char]] if char in KEYS else ["shift", KEYS[SHIFTED[char]]]
            for down, names in ((True, keys), (False, keys[::-1])):
                self._qmp.execute("input-send-event", events=[
                    {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": name}}} for name in names])
                time.sleep(0.01)  # the keyboard controller holds only a few key codes

    def plug_medium(self):
        """Plug the USB drive in that was held back."""
        self.note("medium plugged in")
        self._qmp.execute("device_add", driver="usb-storage", id="medium", drive="later")

    def unplug_medium(self):
        """Pull the USB drive with the ISO out."""
        self.note("medium unplugged")
        self._qmp.execute("device_del", id="medium")

    def change_disc(self, path):
        """Put another disc into the optical drive, whether the guest has locked it or not."""
        self.note(f"disc changed to {Path(path).name}")
        self._qmp.execute("blockdev-change-medium", id="medium", filename=str(path), format="raw", force=True)

    def event(self, content):
        """Keep something that the test did, for the trace and for the receipt."""
        self.note(content)
        self.events.append(f"{content}, {self.elapsed():.1f} s after the launch")

    def cut_power(self, moment=""):
        """End the machine at once. The guest gets no chance to write anything. With `lossy`, what it had not flushed is lost."""
        self.event(f"power cut{f' {moment}' if moment else ''}")
        if self.lossy:
            # Writes that are under way now still get their place in the log, so that it has no gap. What comes after
            # these lengths belongs to stopping the machine and not to the guest.
            self._cut = [self._writes(number).stat().st_size for number in range(len(self.disks))]
            self._qmp.execute("stop")
        self._cut_at = time.time()
        self._process.kill()
        self._process.wait()

    def cut_at(self, pattern, timeout, delay=0):
        """Cut the power when the guest prints a line, or `delay` seconds later."""
        match = self.expect(pattern, timeout)
        time.sleep(delay)
        self.cut_power(f"{f'{delay} s after' if delay else 'at'} {match[0].strip()!r}")
        return match

    def fail(self, disk, operation, sector=None, once=False, error=5):
        """Let a disk (its number) or the "medium" fail from now on: each read, write or flush, or only what touches a sector
        of 512 bytes. `error` is the number of the error, 5 for one of input or output."""
        self._faults += 1
        device, node = ("medium", "medium") if disk == "medium" else (f"device-disk{disk}", f"disk{disk}")
        below = node if disk != "medium" and self.lossy else f"{node}-0"
        rule = {"event": "none", "iotype": operation, "errno": error, "once": once} | (
            {} if sector is None else {"sector": sector})
        self._qmp.execute("blockdev-add", **{"driver": "blkdebug", "node-name": f"fault{self._faults}", "image": below,
                                             "inject-error": [rule], "read-only": disk == "medium"})
        self._qmp.execute("qom-set", path=f"/machine/peripheral/{device}", property="drive", value=f"fault{self._faults}")
        self.event(f"{device} fails {'once' if once else 'always'} to {operation}"
                   f"{'' if sector is None else f' at sector {sector}'} with error {error}")

    def heal(self, disk):
        """Let a disk or the "medium" work again."""
        device, node = ("medium", "medium-0") if disk == "medium" else (
            f"device-disk{disk}", f"disk{disk}" if self.lossy else f"disk{disk}-0")
        self._qmp.execute("qom-set", path=f"/machine/peripheral/{device}", property="drive", value=node)
        self.event(f"{device} works again")

    def unplug_disk(self, number):
        """Take a USB disk away while the guest runs."""
        self.event(f"disk{number} unplugged")
        self._qmp.execute("device_del", id=f"device-disk{number}")

    def _ended_by(self):
        """QEMU's word for how the guest ended, if it did so itself."""
        if self._qmp:
            self._qmp.drain()
            for event in self._qmp.events:
                if event.get("event") == "SHUTDOWN":
                    self.exit_reason = event["data"]["reason"]
                    at = event.get("timestamp", {})
                    self._ended_at = at.get("seconds", 0) + at.get("microseconds", 0) / 1e6
        return self.exit_reason

    def firmware_log(self):
        """What the firmware wrote to its debug port (SeaBIOS only; release OVMF is silent)."""
        try:
            return (self.out_dir / "firmware-debug.log").read_text(errors="replace")
        except FileNotFoundError:
            return ""

    def wait_exit(self, timeout):
        """Wait for the guest to power off or reboot and return QEMU's exit status.

        `exit_reason` is then QEMU's word for it: guest-shutdown, guest-reset, guest-panic, ...
        """
        try:
            status = self._process.wait(timeout)
        except subprocess.TimeoutExpired:
            raise SerialTimeout(f"the guest did not stop within {timeout:.0f} s; {self.tail()}") from None
        self._ended_by()
        return status
