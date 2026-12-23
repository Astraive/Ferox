"""OSB-179: both ends of the serial line use one speed and framing."""
import evidence
import terminal_fixture as terminal
from ferox_image.live_terminal import check_capture

ticket = evidence.Ticket(
    "OSB-179", "Serial configuration receipt",
    limits=("Compares settings. QEMU's serial line carries bytes at any speed, so only real hardware can show the "
            "garbled text of a mismatch.",))
SETTING = "ttyS0,115200n8"


@ticket.reference("Compare the menu, the kernel, the login and the capture.",
                  expected="The captured text decodes without replacement characters.",
                  require={"problems": [], "capture": []}, inputs=terminal.INPUTS)
def matching_settings(work):
    return {"problems": terminal.problems(work, terminal.serial_login, SETTING),
            "capture": terminal.live.found(check_capture(terminal.policy(work), SETTING))}


@ticket.contrasting("Capture with 9600 baud.",
                    expected="Flag the mismatch before treating unreadable output as a guest failure.",
                    require={"capture": [{"code": "serial-mismatch", "at": "/capture", "subject": "ttyS0",
                                          "related": ["declared", "capture"]}],
                             "pairs": [["login", "capture"], ["login", "capture"]]}, inputs=terminal.INPUTS)
def slow_capture(work):
    found = terminal.problems(work, terminal.serial_login, "ttyS0,9600n8")
    return {"capture": terminal.live.found(check_capture(terminal.policy(work), "ttyS0,9600n8")),
            "pairs": [problem["related"] for problem in found if problem["code"] == "serial-mismatch"]}
