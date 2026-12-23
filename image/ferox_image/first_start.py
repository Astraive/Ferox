"""Use a staged root before it is packed: log the live user in to its shell there, and start every command it should have.

The root is under a layer in memory, in namespaces of its own and without network, so it stays as it is. No kernel or
service of the image runs here; the tests in a virtual machine do that.
"""
from collections.abc import Iterable
from pathlib import Path
import os
import shlex
import subprocess
import tempfile

from .documents import Diagnostic, Refusal

DEVICES = ("null", "zero", "full", "random", "urandom", "tty")
BOUNDARY = r'''
layer=$1 root=$2 without=$3 user=$4 inside=$5
mount -t tmpfs -o mode=0755 layer "$layer"
mkdir "$layer"/{lower,upper,work,root}
mount --bind "$root" "$layer/lower"
mount -o remount,bind,ro "$layer/lower"
cd "$layer"
mount -t overlay -o lowerdir=lower,upperdir=upper,workdir=work overlay root
[[ -z "$without" ]] || rm -- "root/$without"
mount -t proc -o nosuid,nodev,noexec proc root/proc
mount -t tmpfs -o nosuid,mode=0755 dev root/dev
for name in ''' + " ".join(DEVICES) + r'''; do : >"root/dev/$name"; mount --bind "/dev/$name" "root/dev/$name"; done
mount -t tmpfs -o nosuid,nodev,mode=0755 run root/run
exec chroot root /usr/bin/env -i TERM=linux PATH=/usr/bin:/usr/sbin runuser --login "$user" --command "$inside"
'''
# A command starts when the kernel and the loader take it. What it says about an option it does not know is no matter.
INSIDE = r'''
printf 'USER\t%s\nSHELL\t%s\nDESKTOP\t%s\n' "$(id --user --name)" "$BASH_VERSION" "${DISPLAY-}${WAYLAND_DISPLAY-}"
for name in NAMES; do
    if ! path="$(type -P "$name")"; then printf 'ABSENT\t%s\n' "$name"; continue; fi
    said="$(timeout 20 "$path" --version </dev/null 2>&1)" && status=0 || status=$?
    case $status in 124 | 126 | 127 | 13[0-9]) printf 'BROKEN\t%s\t%s\t%s\n' "$name" "$status" "${said%%$'\n'*}" ;; *) printf 'STARTS\t%s\t%s\n' "$name" "$path" ;; esac
done
printf 'END\n'
'''


def run(root: Path, user: str, commands: Iterable[str], without: str = "") -> str:
    """The transcript of one login. `without` is a file of the root that is taken away in the layer first."""
    inside = INSIDE.replace("NAMES", " ".join(map(shlex.quote, commands)))
    with tempfile.TemporaryDirectory(prefix="ferox-first-start-") as layer:
        done = subprocess.run([
            "unshare", "--mount", "--pid", "--fork", "--kill-child", "--uts", "--ipc", "--net", "--", "bash", "-euo", "pipefail",
            "-c", BOUNDARY, "first-start", layer,
            os.fspath(root.resolve()),
            without.lstrip("/"), user, inside
        ], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=False, timeout=600)
    return done.stdout + f"STATUS\t{done.returncode}\n"


def judge(transcript: str, user: str, commands: Iterable[str]) -> dict:
    """The root is ready when the user reached the shell without a desktop, and every command starts from there."""
    rows = [line.split("\t") for line in transcript.splitlines()]
    said = {row[0]: row[1:] for row in rows if row[0] in ("USER", "SHELL", "DESKTOP", "END", "STATUS")}
    starts = {row[1]: row[2] for row in rows if row[0] == "STARTS"}
    found = []
    if said.get("USER") != [user] or not said.get("SHELL", [""])[0]:
        found.append(Diagnostic("no-shell", "/login", f"the login ended with {rows[-1:]} and no shell of {user}", subject=user))
    else:
        if said.get("DESKTOP") != [""]:
            found.append(Diagnostic("desktop-required", "/login", "the session belongs to a desktop", subject=user))
        gone, broken = {row[1] for row in rows if row[0] == "ABSENT"}, {row[1]: row[2:] for row in rows if row[0] == "BROKEN"}
        found += [
            Diagnostic("missing-command", "/commands", "is not on the search path", subject=name) if name in gone else Diagnostic(
                "broken-command", "/commands", f"does not start: {broken.get(name, 'nothing was said about it')}", subject=name)
            for name in commands if name not in starts
        ]
        if "END" not in said:
            found.append(Diagnostic("unfinished", "/login", "the transcript has no end", subject=user))
    if found:
        raise Refusal(found)
    return {"user": user, "shell": f"bash {said['SHELL'][0]}", "commands": starts}
