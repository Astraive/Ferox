"""OSB-185: commands are looked up in the guest, never on the build machine."""
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile

import evidence
import live_fixture as live
from ferox_image.live_terminal import check_commands, decode, resolve_commands

ticket = evidence.Ticket(
    "OSB-185", "Guest command resolution table",
    limits=("Made-up roots. The table of a running guest is in the receipts in tests/boot/observed.",))
POLICY = "image/live-terminal.json"
HELPER = "ferox-builder-helper"


def guest(directory, commands):
    root = Path(directory, "guest")
    live.lay_out(root, {f"usr/bin/{name}": "" for name in commands}, {"bin": "usr/bin", "usr/local/bin/pager": "/bin/less"})
    for path in (root / "usr/bin").iterdir():
        path.chmod(0o755)
    return root


@ticket.reference("Resolve every essential command by the guest's own search path.",
                  expected="Required utilities resolve inside approved guest locations.",
                  require={"problems": [], "linked": "/usr/bin/less"}, inputs=(POLICY,))
def inside_the_guest(work):
    policy = decode((work / "live-terminal.json").read_bytes())
    with tempfile.TemporaryDirectory(prefix="ferox-commands-") as directory:
        root = guest(directory, policy.commands)
        return {"table": resolve_commands(root, policy.search_path, policy.commands),
                "linked": resolve_commands(root, policy.search_path, ["pager"])["pager"],
                "problems": live.found(check_commands(policy, root))}


@ticket.contrasting("Require a helper that only the build machine has, also behind an absolute link in the guest.",
                    expected="Report unresolved guest tooling rather than counting the host helper.",
                    require={"onTheBuildMachine": True, "problems": [
                        {"code": "unresolved-command", "at": "/usr/local/sbin:/usr/local/bin:/usr/bin", "subject": HELPER,
                         "related": []}]}, inputs=(POLICY,))
def builder_helper(work):
    policy = decode((work / "live-terminal.json").read_bytes())
    with tempfile.TemporaryDirectory(prefix="ferox-commands-") as directory:
        root = guest(directory, policy.commands)
        helper = Path(directory, "builder", HELPER)
        helper.parent.mkdir()
        helper.write_text("#!/bin/sh\n")
        helper.chmod(0o755)
        (root / "usr/bin" / HELPER).symlink_to(helper)
        policy = replace(policy, commands=(*policy.commands, HELPER))
        return {"onTheBuildMachine": shutil.which(HELPER, path=helper.parent) is not None,
                "problems": live.found(check_commands(policy, root))}
