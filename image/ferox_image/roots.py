"""Bind a native package root to the approved base. Reads a root's own package records and never writes to it."""
from dataclasses import dataclass
from pathlib import Path
import re

from .documents import Diagnostic, Refusal, refuse
from .lock import Lock
from .targets import Policy

DPKG_STATUS = "var/lib/dpkg/status"


@dataclass(frozen=True)
class Installed:
    name: str
    version: str
    architecture: str


@dataclass(frozen=True)
class Root:
    package_format: str
    packages: dict[str, Installed]


def read_root(root: Path, inventory: str) -> Root:
    """Read what a root says about itself. `inventory` is where a pacman root keeps its records."""
    found = []
    entries = [read_desc(path) for path in sorted((root / inventory).glob("*/desc"))]
    if entries:
        found.append(Root("pacman", {entry.name: entry for entry in entries}))
    if (root / DPKG_STATUS).is_file():
        text = (root / DPKG_STATUS).read_text(encoding="utf-8")
        blocks = [dict(re.findall(r"^(Package|Status|Version|Architecture): (.+)$", block, re.MULTILINE))
                  for block in text.split("\n\n")]
        found.append(Root("dpkg", {block["Package"]: Installed(block["Package"], block["Version"],
                                                               block["Architecture"])
                                   for block in blocks if block.get("Status", "").endswith(" installed")}))
    if len(found) != 1:
        raise refuse("unclear-root", "/", "a root must hold the records of exactly one package manager",
                     related=tuple(item.package_format for item in found))
    return found[0]


def read_desc(path: Path) -> Installed:
    blocks = path.read_text(encoding="utf-8").strip().split("\n\n")
    fields = {name: values for name, *values in (block.split("\n") for block in blocks)}
    return Installed(fields["%NAME%"][0], fields["%VERSION%"][0], fields["%ARCH%"][0])


def bind(policy: Policy, lock: Lock, target: str, root: Path) -> dict:
    """Name the package namespace that a root belongs to, after checking it against the base and the lock.

    Packages the lock does not know are listed: the build system also holds what came with the bootstrap.
    """
    found = read_root(root, policy.base.inventory)
    check_format(policy, found)
    locked = {package.name: package for package in lock.packages if package.target == target}
    problems = [problem for name in sorted(locked) for problem in compare(policy, lock, target, name,
                                                                          found.packages.get(name))]
    if problems:
        raise Refusal(problems)
    return {"namespace": f"{policy.base.name}:{target}", "packageFormat": found.package_format,
            "base": {"snapshot": lock.snapshot.alias, "identity": lock.snapshot.identity},
            "inventory": policy.base.inventory, "locked": len(locked),
            "notInLock": sorted(f"{package.name} {package.version}" for name, package in found.packages.items()
                                if name not in locked)}


def include(policy: Policy, lock: Lock, target: str, source: Path, name: str) -> str:
    """Accept one package of another root only when it is the very package that the lock names."""
    found = read_root(source, policy.base.inventory)
    check_format(policy, found, name)
    if problems := compare(policy, lock, target, name, found.packages.get(name)):
        raise Refusal(problems)
    return next(package.key for package in lock.packages if (package.target, package.name) == (target, name))


def check_format(policy: Policy, root: Root, name: str | None = None) -> None:
    if root.package_format != policy.base.package_format:
        raise refuse("foreign-root", "/root", f"this is a {root.package_format} root, and the {policy.base.name} base "
                     f"uses {policy.base.package_format}", subject=name)


def compare(policy: Policy, lock: Lock, target: str, name: str, package: Installed | None) -> list[Diagnostic]:
    locked = next((item for item in lock.packages if (item.target, item.name) == (target, name)), None)
    if package is None or locked is None:
        where = "the root" if package is None else f"the lock's {target} list"
        return [Diagnostic("missing-package", "/root", f"{where} does not have it", subject=name)]
    if (package.version, package.architecture) == (locked.version, locked.architecture):
        return []
    return [Diagnostic("foreign-base", "/root", f"it is {package.version} for {package.architecture}, but the "
                       f"{policy.base.name} snapshot {lock.snapshot.alias} has {locked.version} for "
                       f"{locked.architecture}", subject=name, related=(locked.key,))]


def locate(root: Path, name: str) -> Path | None:
    """Follow a path the way a program inside the root would, so that no link can lead out of it."""
    waiting, path = [part for part in reversed(name.split("/")) if part], root
    for _ in range(10_000):
        if not waiting:
            return path
        part = waiting.pop()
        if part == "..":
            path = path if path == root else path.parent
        elif part != ".":
            following = path / part
            if following.is_symlink():
                link = str(following.readlink())
                path = root if link.startswith("/") else path
                waiting.extend(item for item in reversed(link.split("/")) if item)
            elif following.exists():
                path = following
            else:
                return None
    return None  # a loop of links


def owners(root: Path, inventory: str) -> dict[str, Installed]:
    """The package that owns each file, from pacman's own lists. Paths have no leading slash."""
    result = {}
    for path in sorted((root / inventory).glob("*/files")):
        package = read_desc(path.with_name("desc"))
        lines = path.read_text(encoding="utf-8").split("\n\n")[0].splitlines()
        result.update(dict.fromkeys((line for line in lines[1:] if not line.endswith("/")), package))
    return result
