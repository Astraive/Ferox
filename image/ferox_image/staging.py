"""Copy files of this repository into a build with metadata that does not depend on who builds, when or how."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
import os
import shutil

from .documents import Diagnostic, Refusal, refuse


@dataclass(frozen=True)
class Owners:
    """The numbers of the guest's own accounts. The builder's account database is never looked at."""
    users: Mapping[str, int]
    groups: Mapping[str, int]

    @classmethod
    def of(cls, identities: Iterable) -> "Owners":
        identities = tuple(identities)
        return cls({one.name: one.uid for one in identities}, {one.name: one.gid for one in identities})

    def numbers(self, owner: str) -> tuple[int, int]:
        user, _, group = owner.partition(":")
        found = [Diagnostic(f"unknown-{kind}", "/identities", "the guest has no such account, and the builder's is not "
                            "used", subject=name)
                 for kind, name, known in (("user", user, self.users), ("group", group, self.groups)) if name not in known]
        if found:
            raise Refusal(found)
        return self.users[user], self.groups[group]


def place(source: Path, destination: Path, owner: tuple[int, int], epoch: int) -> None:
    """Copy a tree in the order of its names. git keeps only names, bytes, links and whether a file is a program."""
    if os.path.lexists(destination):
        raise refuse("existing-destination", "/", f"{destination} exists")
    if source.is_symlink():
        destination.symlink_to(source.readlink())
    elif source.is_dir():
        destination.mkdir()
        for path in sorted(source.iterdir(), key=lambda path: os.fsencode(path.name)):
            place(path, destination / path.name, owner, epoch)
        destination.chmod(0o755)
    elif source.is_file():
        shutil.copyfile(source, destination)
        destination.chmod(0o755 if source.stat().st_mode & 0o100 else 0o644)
    else:
        raise refuse("unexpected-type", "/", f"{source} is no file, directory or link")
    os.chown(destination, *owner, follow_symlinks=False)  # after the mode of a plain file, which has no special bits
    os.utime(destination, (epoch, epoch), follow_symlinks=False)
