#!/usr/bin/env python3
"""A stand-in for QEMU that starts nothing: it answers the control protocol and plays the console of a made-up guest.

The harness starts it like QEMU, so its own steps are real and only the guest is not. FEROX_STAND_IN names a JSON file:
"firmwareLog" (what SeaBIOS writes to its debug port), "console" (the lines before the prompt), "shell" (whether the prompt answers),
"facts" (the output of each command), "cards" (network cards to report), "loseConsole" (close it before the prompt, and go on),
"end" (stop by itself after the console, or after a lost one, with this reason), "die" (QEMU ends without a word) and "accelerator".
"""
import json
import os
from pathlib import Path
import re
import signal
import socket
import sys
import threading
import time

PROMPT = "[live@ferox ~]$ "
QUESTION = re.compile(r"printf 'FEROX-%s:%s\\n' '([0-9a-f]{16})' \"\$\(\((\d+) \* (\d+)\)\)\"")
COMMAND = re.compile(r"printf '\\n<%s\\n' (\w+); \{ (.*); \} 2>&1; ", re.DOTALL)


class Machine:
    def __init__(self, command: list[str], scene: dict):
        self.scene, self.command = scene, command
        values = {word: value for word, value in zip(command, command[1:])}
        self.kind = values["-machine"]
        self.accelerator = scene.get("accelerator", "kvm" if values["-accel"] == "kvm" else "tcg")
        devices = {name: int(number) for name, number in re.findall(r"socket,id=(\w+),fd=(\d+)", " ".join(command))}
        self.console, self.control = (socket.socket(fileno=devices[name]) for name in ("console", "qmp"))
        self.debug = Path(re.search(r"file,id=debug,path=(\S+)", " ".join(command))[1])
        self.lock = threading.Lock()

    def tell(self, message: dict) -> None:
        with self.lock:
            self.control.sendall(json.dumps(message).encode() + b"\n")

    def answer(self, request: dict) -> object:
        match request["execute"]:
            case "query-version":
                return {"qemu": {"major": 0, "minor": 0, "micro": 0}, "package": "stand-in"}
            case "query-kvm":
                return {"enabled": self.accelerator == "kvm", "present": self.accelerator == "kvm"}
            case "qom-get":
                return f"{self.kind}-stand-in-machine"
            case "query-status":
                return {"status": "running"}
            case "query-pci":
                cards = [{"class_info": {"class": 0x0200}, "id": {"vendor": 0x1AF4, "device": 0x1000}}] * self.scene.get("cards", 0)
                return [{"devices": [{"class_info": {"class": 0x0101}, "id": {"vendor": 0x8086, "device": 0x7010}}, *cards]}]
            case "query-block":
                drives = [dict(part.partition("=")[::2] for part in value.split(","))
                          for word, value in zip(self.command, self.command[1:]) if word == "-drive"]
                return [{"device": drive.get("id", f"pflash{drive.get('unit')}"),
                         "inserted": {"file": drive["file"], "ro": drive.get("readonly") == "on"}} for drive in drives]
        return {}

    def serve(self) -> None:
        self.tell({"QMP": {}})
        for line in self.control.makefile("rb"):
            request = json.loads(line)
            self.tell({"return": self.answer(request)})
            if request["execute"] == "cont":
                threading.Thread(target=self.guest, daemon=True).start()
        os._exit(0)

    def say(self, text: str) -> None:
        self.console.sendall(text.replace("\n", "\r\n").encode())

    def guest(self) -> None:
        self.debug.write_text(self.scene.get("firmwareLog", ""))
        self.say("".join(line + "\n" for line in self.scene.get("console", ())))
        if self.scene.get("loseConsole"):
            self.console.shutdown(socket.SHUT_RDWR)
            time.sleep(0.1)  # a guest that ends does so later
        if self.scene.get("die"):
            os._exit(134)
        if reason := self.scene.get("end"):
            now = time.time()
            self.tell({"event": "SHUTDOWN", "data": {"guest": True, "reason": reason},
                       "timestamp": {"seconds": int(now), "microseconds": int(now % 1 * 1e6)}})
            os._exit(0)
        if self.scene.get("loseConsole"):
            return
        if self.scene.get("shell"):
            self.say(PROMPT)
            for line in self.typed():
                self.say(line + "\n")
                if question := QUESTION.search(line):
                    self.say(f"FEROX-{question[1]}:{int(question[2]) * int(question[3])}\n")
                elif asked := COMMAND.search(line):
                    output = self.scene.get("facts", {}).get(asked[2])
                    self.say(f"\n<{asked[1]}\n{output or ''}\n{asked[1]}:{int(output is None)}>\n")
                self.say(PROMPT)

    def typed(self):
        waiting = b""
        while data := self.console.recv(65536):
            *whole, waiting = (waiting + data).split(b"\r")
            yield from (line.decode() for line in whole)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    Machine(sys.argv[1:], json.loads(Path(os.environ["FEROX_STAND_IN"]).read_text(encoding="utf-8"))).serve()
