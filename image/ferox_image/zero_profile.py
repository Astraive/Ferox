"""Does a running image keep the promise of the zero-profile baseline? One verdict for each part, from what was observed.

An observation has the image and the target that it was made of. Without them, or without the fact that a part is about,
the verdict is "Not run". Nothing is taken over from another observation.
"""
from collections.abc import Mapping
import re

from .root_ledger import PROFILE_STATE

DESKTOP = re.compile(r"graphical(?:-session)?\.target|display-manager\.service|(?:gdm|sddm|lightdm|lxdm|greetd|ly)(?:@.*)?\.service"
                     r"|.*(?:wayland|xorg|gnome-shell|plasma|sway|hyprland).*", re.IGNORECASE)
NETWORK_FIRST = re.compile(r"network-online\.target|.*-wait-online(?:@.*)?\.service|(?:sshd|cloud-|sssd).*")
# Units that ask a repository or a mirror, also those that do not wait for the network.
REPOSITORY = re.compile(r"(?:pacman-(?:sync|filesdb-refresh)|reflector|archlinux-keyring-wkd-sync|pkgfile-update|pamac-.*|packagekit"
                        r"|scud-.*)\.(?:service|timer)")
IDENTITY = {"image": r"sha256:[0-9a-f]{64}", "revision": r"[0-9a-f]{40}", "target": r"[a-z0-9-]+"}


def profiles(seen) -> str | None:
    found = [path for path in seen["ferox"] if PROFILE_STATE.fullmatch(path.lstrip("/"))]
    return f"belongs to a selected profile: {', '.join(found)}" if found else None


def desktop(seen) -> str | None:
    found = sorted(filter(DESKTOP.fullmatch, seen["started"]))
    if seen["defaultTarget"] != "multi-user.target":
        return f"the default target is {seen['defaultTarget']}"
    return f"a desktop started: {', '.join(found)}" if found else None


def console(seen) -> str | None:
    login = seen["login"]
    if not re.fullmatch(r"/dev/tty\w+", login["terminal"]):
        return f"the prompt is on {login['terminal']}, which is no local console"
    return f"{login['typed']} entries were needed before the prompt" if login["typed"] else None


def remote_step(seen) -> str | None:
    if seen["interfaces"] != ["lo"]:
        return f"the guest was not offline, it had {', '.join(seen['interfaces'])}"
    found = sorted(filter(NETWORK_FIRST.fullmatch, seen["started"]))
    if found or seen["listeners"]:
        return f"asks for the network or a remote sign-in: {', '.join(found + seen['listeners'])}"
    found = sorted(filter(REPOSITORY.fullmatch, seen["started"]))
    return f"asks a repository: {', '.join(found)}" if found else None


def administration(seen) -> str | None:
    return None if seen["rootAccount"] == ["root", "L"] else f"sudo passwd -S root said {seen['rootAccount']}"


# What each part of the baseline needs to be known, and what speaks against it.
PARTS = {
    "zero-profiles": (("ferox",), profiles),
    "no-desktop": (("defaultTarget", "started"), desktop),
    "local-console": (("login",), console),
    "no-remote-step": (("interfaces", "started", "listeners"), remote_step),
    "local-administration": (("rootAccount",), administration),
}


def judge(observation: Mapping) -> dict[str, dict]:
    """A verdict for each part: Pass, Fail with what speaks against it, or Not run with what is missing."""
    unnamed = [name for name, form in IDENTITY.items() if not re.fullmatch(form, str(observation.get(name, "")))]
    seen, verdicts = observation.get("seen", {}), {}
    for part, (needed, against) in PARTS.items():
        missing = [f"no exact {name}" for name in unnamed] or [f"{name} was not observed" for name in needed if name not in seen]
        reason = "; ".join(missing) or against(seen)
        verdicts[part] = {"verdict": "Not run" if missing else "Fail" if reason else "Pass", "reason": reason}
    return verdicts
