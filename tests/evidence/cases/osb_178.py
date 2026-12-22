"""OSB-178: every stage of the start uses the declared console."""
import evidence
import terminal_fixture as terminal
from ferox_image.live_terminal import boot_stages

ticket = evidence.Ticket(
    "OSB-178", "Console routing map",
    limits=("Reads the image's own boot menus with a made-up login unit. The build checks the real one.",
            "systemd-boot has no console setting. It writes where the firmware does, a transition outside the image."))


@ticket.reference("Follow the serial console through both boot routes to the login and the capture.",
                  expected="Each resolves to the same approved terminal or recorded transition.",
                  require={"routes": {"bios": ["bios menu ttyS0", "bios kernel tty0", "bios kernel ttyS0"],
                                      "uefi": ["uefi kernel tty0", "uefi kernel ttyS0"]}, "problems": []},
                  inputs=terminal.INPUTS)
def one_endpoint(work):
    return {"routes": {route: [f"{stage.name} {stage.device}" for stage in stages]
                       for route, stages in boot_stages(work).items()},
            "problems": terminal.problems(work, terminal.serial_login, "ttyS0,115200n8")}


@ticket.contrasting("Move only the login to the second serial port.",
                    expected="Report the disconnected stage pair.",
                    require={"pairs": [["bios kernel", "login"], ["uefi kernel", "login"]]}, inputs=terminal.INPUTS)
def moved_login(work):
    found = terminal.problems(work, lambda files, links: terminal.serial_login(files, links, "ttyS1"))
    return {"pairs": [problem["related"] for problem in found if problem["code"] == "disconnected-stages"],
            "problems": found}
