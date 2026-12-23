"""Console matching against a scripted peer and a real bash; no QEMU involved."""

import json
import os
from pathlib import Path
import pty
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import serial_vm
from serial_vm import ROOT_PROMPT, SerialChannel, SerialClosed, SerialTimeout, TerminalText

PROMPT = "[root@ferox ~]# "


def clean(data):
    return TerminalText().feed(data)


class TerminalTextTests(unittest.TestCase):
    def test_drops_escape_sequences(self):
        for raw in (b"\x1b[0;1;39m", b"\x1b[?2004h", b"\x1b[6n", b"\x1b[=3h", b"\x1b(B", b"\x1b7", b"\x1b[!p",
                    b"\x1b]11;?\x1b\\", b"\x1b]0;title\x07", b"\x1bP+q544e\x1b\\",
                    b"\x1b]3008;start=0123;type=shell;cwd=/root\x1b\\", b"\x00", b"\x07"):
            with self.subTest(raw):
                self.assertEqual(clean(b"a" + raw + b"b"), "ab")

    def test_line_endings(self):
        self.assertEqual(clean(b"a\r\nb\r\r\nc\nd"), "a\nb\nc\nd")
        self.assertEqual(clean(b"progress 1\rprogress 2\r\n"), "progress 1\nprogress 2\n")
        self.assertEqual(clean(b"left\x1b[5;1Hright"), "left\nright")

    def test_chunk_boundaries_do_not_matter(self):
        raw = ("[\x1b[0;32m  OK  \x1b[0m] Reached \u2026\r\n\x1b]3008;start=1\x1b\\\x1b[?2004h" + PROMPT).encode()
        whole = clean(raw)
        self.assertEqual(whole, "[  OK  ] Reached \u2026\n" + PROMPT)
        terminal = TerminalText()
        self.assertEqual("".join(terminal.feed(raw[i:i + 1]) for i in range(len(raw))), whole)

    def test_an_undecodable_byte_is_kept_even_inside_a_sequence(self):
        self.assertEqual(clean(b"a\xffb\x1b]0;ti\xfftle\x07\x1b[1\xff;2Hc"), "a\ufffdb\ufffd\ufffd\nc")

    def test_interrupted_sequence_does_not_swallow_the_following_output(self):
        self.assertEqual(clean(b"\x1b]3008;start=1\r\nnext line"), "\nnext line")
        self.assertEqual(clean(b"\x1b[3\r\nnext line"), "\nnext line")
        self.assertEqual(clean(b"\x1b]0;x\x1b[0mtext"), "text")


class ReplayTests(unittest.TestCase):
    """What a disk keeps of QEMU's log of its writes."""

    SECTOR = 512

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.log, self.image = Path(directory.name) / "log", Path(directory.name) / "image"
        self.image.write_bytes(b"." * 8 * self.SECTOR)

    def record(self, *entries):
        """Each entry is a sector, the letters to write there, and the flags."""
        data = b"header".ljust(self.SECTOR, b"\0")
        ends = []
        for sector, letters, flags in entries:
            sectors = letters if isinstance(letters, int) else len(letters)
            data += struct.pack("<QQQQ", sector, sectors, flags, 0).ljust(self.SECTOR, b"\0")
            if not isinstance(letters, int):
                data += b"".join(letter.encode() * self.SECTOR for letter in letters)
            ends.append(len(data))
        self.log.write_bytes(data + bytes(3 * self.SECTOR))
        return ends

    def letters(self):
        data = self.image.read_bytes()
        return "".join(chr(data[place]) if data[place] else "0" for place in range(0, len(data), self.SECTOR))

    def test_everything_is_kept_after_an_ordinary_end(self):
        self.record((0, "ab", 0), (0, 0, 1), (3, "c", 0))
        self.assertEqual(serial_vm.replay_writes(self.log, self.image), (2, 0))
        self.assertEqual(self.letters(), "ab.c....")

    def test_only_flushed_writes_survive_a_cut(self):
        ends = self.record((0, "ab", 0), (0, 0, 1), (3, "c", 0), (4, "d", 0))
        self.assertEqual(serial_vm.replay_writes(self.log, self.image, ends[-1]), (1, 2))
        self.assertEqual(self.letters(), "ab......")

    def test_a_flush_after_the_cut_saves_nothing(self):
        ends = self.record((0, "a", 0), (0, 0, 1), (1, "b", 0), (0, 0, 1))
        self.assertEqual(serial_vm.replay_writes(self.log, self.image, ends[2]), (1, 1))
        self.assertEqual(self.letters(), "a.......")

    def test_later_writes_win_and_a_discarded_area_reads_as_zeros(self):
        page = 8  # sectors; a file system makes holes of whole pages
        self.image.write_bytes(b"." * 2 * page * self.SECTOR)
        self.record((0, "a", 0), (0, "b", 0), (page, page, 4), (0, 0, 1))
        serial_vm.replay_writes(self.log, self.image)
        self.assertEqual(self.letters(), "b......." + "0" * page)


class ChannelTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)
        ours, self.peer = socket.socketpair()
        self.addCleanup(self.peer.close)
        self.channel = SerialChannel(ours, self.out)
        self.addCleanup(self.channel.close)

    def serve(self, answer, greeting=PROMPT):
        """Greet, then pass every line typed to answer(line, number), which returns the output."""
        def loop():
            pending, number = b"", 0
            self.peer.sendall(greeting.encode())
            while data := self.peer.recv(4096):
                pending += data
                while b"\r" in pending:
                    line, pending = pending.split(b"\r", 1)
                    number += 1
                    self.peer.sendall(answer(line.decode(), number).encode())
        thread = threading.Thread(target=self.quietly, args=(loop,), daemon=True)
        thread.start()

    @staticmethod
    def quietly(loop):
        try:
            loop()
        except OSError:
            pass  # the test closed the console

    def events(self):
        return [json.loads(line) for line in (self.out / "transcript.jsonl").read_text().splitlines()]


def solve(line):
    """What a shell prints for the challenge."""
    nonce, a, b = re.search(r"'([0-9a-f]{16})' \"\$\(\((\d+) \* (\d+)\)\)\"", line).groups()
    return f"FEROX-{nonce}:{int(a) * int(b)}"


class ExpectTests(ChannelTestCase):
    def test_matches_in_order_and_keeps_the_rest(self):
        self.peer.sendall(b"one two one")
        self.assertEqual(self.channel.expect("one", 1).start(), 0)
        self.assertEqual(self.channel.expect("one", 1, consume=False).start(), 8)
        self.assertEqual(self.channel.expect("one", 1).start(), 8)
        with self.assertRaises(SerialTimeout):
            self.channel.expect("one", 0.05)

    def test_match_may_arrive_in_pieces(self):
        def drip():
            for byte in b"\x1b[1mlog\x1b[0min: ":
                self.peer.sendall(bytes([byte]))
                time.sleep(0.005)
        threading.Thread(target=drip, daemon=True).start()
        self.channel.expect("^login: $", 2)

    def test_text_at_or_after_the_deadline_does_not_count(self):
        self.peer.sendall(b"ready\n")
        self.channel.expect("ready", 1, consume=False)
        with self.assertRaises(SerialTimeout):
            self.channel.expect("ready", -1)

    def test_constant_output_does_not_extend_the_deadline(self):
        stop = threading.Event()

        def chatter():
            while not stop.wait(0.01):
                self.peer.sendall(b"still working\r\n")
        threading.Thread(target=self.quietly, args=(chatter,), daemon=True).start()
        started = time.monotonic()
        with self.assertRaises(SerialTimeout):
            self.channel.expect("done", 0.3)
        stop.set()
        self.assertLess(time.monotonic() - started, 1)

    def test_closed_console_is_reported_at_once(self):
        self.peer.sendall(b"last words\n")
        self.peer.close()
        started = time.monotonic()
        with self.assertRaisesRegex(SerialClosed, "last words"):
            self.channel.expect("never", 30)
        self.assertLess(time.monotonic() - started, 5)


class ChallengeTests(ChannelTestCase):
    def test_answer_after_a_wrapped_echo_and_bracketed_paste(self):
        def shell(line, _number):
            echo = line[:64] + " \r" + line[64:]  # how readline wraps at 80 columns
            return f"{echo}\r\n\x1b[?2004l\r{solve(line)}\r\n\x1b]3008;start=1\x1b\\\x1b[?2004h{PROMPT}"
        self.serve(shell, greeting="\x1b[?2004h" + PROMPT)
        answer = self.channel.challenge(ROOT_PROMPT, 5)
        self.assertEqual(answer.attempts, 1)
        self.assertNotIn(answer.expected, answer.command)
        self.assertLessEqual(answer.prompt_at, answer.sent_at)
        self.assertLess(answer.sent_at, answer.answered_at)
        directions = [event["direction"] for event in self.events()]
        self.assertEqual(directions[:3], ["rx", "tx", "rx"])
        self.assertEqual({event["session"] for event in self.events()}, {self.channel.session})

    def test_banner_without_a_shell_fails(self):
        self.serve(lambda line, number: "")
        with self.assertRaises(SerialTimeout):
            self.channel.challenge(ROOT_PROMPT, 1.5)

    def test_no_question_is_asked_before_the_prompt(self):
        self.serve(lambda line, number: solve(line) + "\r\n", greeting="ferox login: ")
        with self.assertRaises(SerialTimeout):
            self.channel.challenge(ROOT_PROMPT, 0.3)
        self.assertNotIn("tx", [event["direction"] for event in self.events()])

    def test_echo_only_peer_fails(self):
        self.serve(lambda line, number: f"{line}\r\n{line}\r\n{PROMPT}")
        with self.assertRaises(SerialTimeout):
            self.channel.challenge(ROOT_PROMPT, 1.5)

    def test_answers_that_are_not_an_exact_line_fail(self):
        for name, spoil in {"prefix": "x{}", "suffix": "{}0", "log": "[ 1.000000] {}", "cut": "{:.20}"}.items():
            with self.subTest(name):
                self.setUp()
                self.serve(lambda line, _n: spoil.format(solve(line)) + "\r\n" + PROMPT)
                with self.assertRaisesRegex(SerialTimeout, "FEROX"):
                    self.channel.challenge(ROOT_PROMPT, 0.8, attempts=1)

    def test_stale_answer_fails(self):
        first = []

        def replay(line, _number):
            if line:
                first.append(solve(line))
            # The answer to an earlier question, never to the current one
            return f"\r\n{first[-2] if len(first) > 1 else 'nothing yet'}\r\n{PROMPT}"
        self.serve(replay)
        with self.assertRaises(SerialTimeout):
            self.channel.challenge(ROOT_PROMPT, 1.5)
        self.assertEqual(len(set(first)), 3)

    def test_answer_split_by_a_kernel_message_is_asked_again_with_a_new_nonce(self):
        def shell(line, number):
            if not line:
                return "\r\n" + PROMPT
            answer = solve(line)
            if number == 1:
                answer = answer[:9] + "[   12.345678] usb 1-1: new device\r\n" + answer[9:]
            return f"{line}\r\n{answer}\r\n{PROMPT}"
        self.serve(shell, greeting=PROMPT + "[   11.000000] random: crng init done\r\n")
        self.assertEqual(self.channel.challenge(ROOT_PROMPT, 3).attempts, 2)
        typed = [event["content"] for event in self.events() if event["direction"] == "tx"]
        self.assertEqual(len(set(typed)), 3)  # question, Enter, another question


class RunTests(ChannelTestCase):
    def test_status_and_output_without_kernel_lines(self):
        def shell(line, _number):
            tag = re.search(r"' ([0-9a-f]{8}); ", line)[1]
            return (f"{line}\r\n\x1b[?2004l\r\r\n<{tag}\r\nfirst\r\n[   12.345678] noise\r\nsecond\r\n"
                    f"\r\n{tag}:3>\r\n\x1b[?2004h{PROMPT}")
        self.serve(shell)
        self.channel.expect(ROOT_PROMPT, 1)
        self.assertEqual(self.channel.run("anything", timeout=5), (3, "first\nsecond"))

    def test_login_types_after_the_prompts_and_redacts_the_password(self):
        def getty(line, number):
            return {1: f"{line}\r\nPassword: ", 2: f"\r\nLast login: Tue\r\n{PROMPT}"}[number]
        self.serve(getty, greeting="Ferox Linux (prototype)\r\n\r\nferox login: ")
        self.channel.login("root", "hunter2", ROOT_PROMPT, 5)
        self.channel.expect(ROOT_PROMPT, 1)  # was left for the challenge
        self.assertNotIn("hunter2", (self.out / "transcript.jsonl").read_text())

    def test_refused_login(self):
        self.serve(lambda line, number: "Password: " if number == 1 else "\r\nLogin incorrect\r\nferox login: ",
                   greeting="ferox login: ")
        with self.assertRaisesRegex(SerialTimeout, "refused"):
            self.channel.login("root", "x", ROOT_PROMPT, 5)


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class RealShellTests(ChannelTestCase):
    """The same conversation with bash's own line editor on a pseudo-terminal."""

    def test_challenge_and_run(self):
        master, slave = pty.openpty()
        environment = {"PATH": os.environ["PATH"], "TERM": "vt220", "HOME": str(self.out),
                       "PS1": r"[root@ferox \W]\$ ".replace(r"\$", "#")}
        shell = subprocess.Popen(["bash", "--norc", "--noprofile", "-i"], stdin=slave, stdout=slave, stderr=slave,
                                 env=environment, cwd=self.out, start_new_session=True)
        os.close(slave)
        self.addCleanup(shell.wait)
        self.addCleanup(shell.kill)

        def pump(read, write):
            try:
                while data := read():
                    write(data)
            except OSError:
                pass
        for pair in ((lambda: os.read(master, 4096), self.peer.sendall),
                     (lambda: self.peer.recv(4096), lambda data: os.write(master, data))):
            threading.Thread(target=pump, args=pair, daemon=True).start()

        self.assertEqual(self.channel.challenge(ROOT_PROMPT, 20).attempts, 1)
        self.assertEqual(self.channel.run("printf 'a b\\n%0100d\\n' 7; false"), (1, "a b\n" + "7".zfill(100)))
        self.assertEqual(self.channel.run("echo done"), (0, "done"))


class AcceleratorTests(unittest.TestCase):
    def start(self, asked, enabled):
        class FakeQMP:
            def __init__(self, _sock):
                self.commands = []

            def execute(self, command, **_arguments):
                self.commands.append(command)
                return {"query-version": {"qemu": {"major": 1, "minor": 2, "micro": 3}, "package": ""},
                        "query-kvm": {"enabled": enabled, "present": True},
                        "qom-get": "pc-test-machine"}.get(command, {})

        vm = serial_vm.SerialVM(accel=asked)
        with mock.patch.object(serial_vm, "QMP", FakeQMP):
            try:
                vm._start(None)
            finally:
                self.commands = vm._qmp.commands
        return vm.identity

    def test_confirmed_accelerator_starts_the_guest(self):
        self.assertEqual(self.start("kvm", True)["accelerator"], "kvm")
        self.assertEqual(self.commands[-1], "cont")
        self.assertEqual(self.start("tcg", False)["machine"], "pc-test")

    def test_another_accelerator_never_runs_the_guest(self):
        for asked, enabled in (("kvm", False), ("tcg", True)):
            with self.subTest(asked), self.assertRaises(serial_vm.AcceleratorMismatch):
                self.start(asked, enabled)
            self.assertNotIn("cont", self.commands)

    def test_kvm_without_a_usable_device_is_unavailable(self):
        with mock.patch.object(serial_vm.shutil, "which", return_value="/usr/bin/true"), \
                mock.patch.object(serial_vm.os, "access", return_value=False), \
                self.assertRaisesRegex(serial_vm.VMUnavailable, "/dev/kvm"):
            serial_vm.SerialVM(accel="kvm").__enter__()


if __name__ == "__main__":
    unittest.main()
