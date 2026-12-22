"""OSB-184: the login shell has all its parts and reads only listed files."""
import os
from pathlib import Path
import tempfile

import evidence
import live_fixture as live
from ferox_image.live_terminal import check_shell, decode

ticket = evidence.Ticket(
    "OSB-184", "Shell startup inventory",
    limits=("Made-up roots with empty files under the listed names. The build checks the image's own files, and the "
            "files that a real login read are in the receipts in tests/boot/observed.",))
POLICY = "image/live-terminal.json"


def shell_problems(work, without=None, extra=None):
    policy = decode((work / "live-terminal.json").read_bytes())
    with tempfile.TemporaryDirectory(prefix="ferox-shell-") as directory:
        names = {"/usr/bin/bash", *policy.shell_needs, *policy.startup, *([extra] if extra else [])} - {without}
        live.lay_out(Path(directory), {name[1:]: "" for name in names}, {"bin": "usr/bin"})
        os.chmod(Path(directory, "usr/bin/bash"), 0o755)
        return live.found(check_shell(policy, Path(directory)))


@ticket.reference("Look up the shell, its libraries and terminal types, and its start files.",
                  expected="Initialization uses only declared local files.", require={"problems": []}, inputs=(POLICY,))
def complete_shell(work):
    return {"problems": shell_problems(work)}


@ticket.contrasting("Remove the line editing library, and in another root add a start file that is not listed.",
                    expected="Report the incomplete shell before the image is promoted.",
                    require={"incomplete": [{"code": "incomplete-shell", "at": "/usr/lib/libreadline.so.8",
                                             "subject": "/bin/bash", "related": []}],
                             "undeclared": [{"code": "undeclared-startup-file", "at": "/etc/profile.d/remote.sh",
                                             "subject": "/etc/profile.d/remote.sh", "related": []}]}, inputs=(POLICY,))
def missing_library(work):
    return {"incomplete": shell_problems(work, without="/usr/lib/libreadline.so.8"),
            "undeclared": shell_problems(work, extra="/etc/profile.d/remote.sh")}
