"""OSB-063: the file system for the build is tried before anything is unpacked on it."""
import errno
import subprocess

import evidence
from ferox_image import workspace
from small_medium import FIXTURE

ticket = evidence.Ticket(
    "OSB-063", "Staging preflight record",
    limits=("The capable file system is the one of this root. The incapable one is a stand-in that behaves like FAT; a test "
            "of the image workflow offers a real FAT disk to scripts/build-iso.sh.",))


class LikeFat(workspace.Properties):
    """No links, no owners, and every mode looks the same."""

    def symbolicLinks(self):  # noqa: N802
        raise OSError(errno.EPERM, "Operation not permitted")

    hardLinks = symbolicLinks  # noqa: N815

    def ownership(self):
        raise OSError(errno.EPERM, "Operation not permitted")

    def modes(self):
        return False


def prepare(work, backend) -> dict:
    """The first two steps of a build: try the directory, then unpack into it."""
    scratch = work / "scratch"
    scratch.mkdir()
    subprocess.run(["tar", "--create", "--file", work / "input.tar", "--directory", work / "small-medium", "profile"], check=True)
    result = {}

    def steps():
        result["properties"] = workspace.probe(scratch, backend)
        subprocess.run(["tar", "--extract", "--file", work / "input.tar", "--directory", scratch], check=True)
    result["refused"] = [[item["code"], item["subject"]] for item in evidence.refusals(steps)]
    result["unpacked"] = sorted(path.relative_to(scratch).as_posix() for path in scratch.rglob("*") if not path.is_dir())
    (work / "input.tar").unlink()
    subprocess.run(["rm", "-r", scratch], check=True)
    return result


@ticket.reference("Try links, owners, modes, capabilities, names and times on the staging file system, then unpack.",
                  expected="Record the required semantics observed.",
                  require={"properties": dict.fromkeys(workspace.REQUIRED, "kept"), "refused": [],
                           "unpacked": ["profile/etc/hostname", "profile/usr/bin/again", "profile/usr/bin/tool"]}, inputs=(FIXTURE,))
def capable(work):
    return prepare(work, workspace.Properties)


@ticket.contrasting("Run the same probe on a stand-in for a file system without links, owners and modes.",
                    expected="Stop before unpacking input archives.",
                    require={"refused": [["missing-property", name] for name in ("symbolicLinks", "hardLinks", "ownership", "modes")],
                             "unpacked": []}, inputs=(FIXTURE,))
def incapable(work):
    return prepare(work, LikeFat)
