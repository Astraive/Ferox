"""OSB-182: an echo is not a shell."""
import socket
import subprocess
import sys
import threading

import evidence

sys.path.insert(0, str(evidence.ROOT / "tests/boot"))
from serial_vm import SerialChannel, SerialTimeout  # noqa: E402

ticket = evidence.Ticket(
    "OSB-182", "Interactive endpoint transcript",
    limits=("The peers are a local shell and a loop, not a guest. The answers of the guest's two terminals are in the "
            "receipts in tests/boot/observed.",))
PROMPT = "ready> "


def accepted(work, answer):
    """Whether the test's challenge takes the peer for a shell."""
    ours, theirs = socket.socketpair()

    def peer():
        theirs.sendall(PROMPT.encode())
        line = ""
        while data := theirs.recv(1):
            char = data.decode()
            theirs.sendall(b"\n" if char == "\r" else data)
            if char == "\r":
                theirs.sendall((answer(line) + PROMPT).encode())
                line = ""
            else:
                line += char
    thread = threading.Thread(target=peer, daemon=True)
    thread.start()
    folder = work / "console"
    folder.mkdir()
    channel = SerialChannel(ours, folder)
    try:
        channel.challenge(PROMPT, 3)
        return True
    except SerialTimeout:
        return False
    finally:
        channel.close()
        thread.join(5)
        theirs.close()
        for path in folder.iterdir():  # times and nonces differ in each run
            path.unlink()


@ticket.reference("Put a fresh question to a terminal with a shell behind it.",
                  expected="The response is attributable to an actual shell on that endpoint.",
                  require={"accepted": True}, inputs=())
def shell_behind_it(work):
    return {"accepted": accepted(work, lambda line: subprocess.run(["bash", "-c", line], capture_output=True, text=True,
                                                                   check=False).stdout)}


@ticket.contrasting("Put it to a terminal that only repeats what is typed, and shows a prompt.",
                    expected="Reject it as proof of interactive access.", require={"accepted": False}, inputs=())
def echo_only(work):
    return {"accepted": accepted(work, lambda line: line + "\n")}
