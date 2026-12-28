#!/usr/bin/env python3
"""Compare the active Rust workspace with crates/inventory.json. See docs/architecture/rust-workspace.md.

  check-workspace.py [ROOT]

Every member has to be in the inventory, at its path and with its build targets, may use only the crates that the inventory
allows, and needs real code and a test. A crate that is only planned stays absent. Prints one line per reason and ends with
exit status 1, or prints the active crates. Changes nothing, and asks only `cargo metadata --no-deps`.
"""
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
import json
import re
import subprocess
import sys
import tomllib

FIELDS = {"name", "path", "library", "programs", "firstPhase", "owns", "mayUse"}
COUNT = 16
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
UNWRITTEN = re.compile(r"\b(?:todo|unimplemented)!")


def cycle(edges: dict[str, set[str]]) -> list[str]:
    try:
        TopologicalSorter(edges).prepare()
    except CycleError as error:
        return [f"the crates use each other in a circle: {' -> '.join(reversed(error.args[1]))}"]
    return []


def inventory_problems(inventory: dict) -> list[str]:
    """What is wrong with the plan itself."""
    if (inventory.get("kind"), inventory.get("schemaVersion")) != ("ferox-crate-inventory", 1):
        return ["crates/inventory.json is no crate inventory of version 1"]
    crates = inventory["crates"]
    names = [crate.get("name") for crate in crates]
    problems = [f"{crate.get('name')}: the inventory needs exactly the fields {', '.join(sorted(FIELDS))}"
                for crate in crates if set(crate) != FIELDS]
    if problems:
        return problems
    if len(names) != COUNT or len(set(names)) != COUNT:
        problems.append(f"the inventory has {len(set(names))} different crates, not {COUNT}")
    for crate in crates:
        problems += [f"{crate['name']}: may use {used}, which is not in the inventory"
                     for used in crate["mayUse"] if used not in names]
        if crate["path"] != f"crates/{crate['name']}":
            problems.append(f"{crate['name']}: its path is not crates/{crate['name']}")
    if any(crate["mayUse"] for crate in crates if crate["name"] == "ferox-core"):
        problems.append("ferox-core: it may use no other crate")
    return problems + cycle({crate["name"]: set(crate["mayUse"]) for crate in crates})


def code_problems(name: str, directory: Path) -> list[str]:
    """Whether a member is only a name. The review decides whether its code is good."""
    texts = [COMMENT.sub("", file.read_text(encoding="utf-8")) for file in sorted(directory.rglob("*.rs"))
             if "target" not in file.relative_to(directory).parts]
    problems = []
    # A function with something in its body, before the first test.
    if not any(re.search(r"\bfn\s+\w+[^{;]*\{\s*[^\s}]", text.split("#[cfg(test)]")[0]) for text in texts
               if "#[test]" not in text.split("#[cfg(test)]")[0]):
        problems.append(f"{name}: a placeholder, without any code")
    if not any("#[test]" in text for text in texts):
        problems.append(f"{name}: it has no test")
    if any(UNWRITTEN.search(text) for text in texts):
        problems.append(f"{name}: some of its code is not written yet")
    return problems


def member_problems(package: dict, planned: dict, root: Path, names: set[str]) -> list[str]:
    name, directory = package["name"], Path(package["manifest_path"]).parent
    problems = []
    if directory != root / planned["path"]:
        problems.append(f"{name}: it is at {directory.relative_to(root)}, not at {planned['path']}")
    kinds = [(target["name"], set(target["kind"])) for target in package["targets"]]
    if any(kind & {"lib", "rlib", "dylib", "proc-macro"} for _, kind in kinds) != planned["library"]:
        problems.append(f"{name}: it should {'' if planned['library'] else 'not '}be a library")
    programs = sorted(target for target, kind in kinds if "bin" in kind)
    # A library may come before its program. Without a library the program is the crate.
    if set(programs) - set(planned["programs"]) or not (planned["library"] or programs == sorted(planned["programs"])):
        problems.append(f"{name}: it has the programs {programs}, not {sorted(planned['programs'])}")
    for dependency in package["dependencies"]:
        used = dependency["name"]
        if used in names and used not in planned["mayUse"]:
            problems.append(f"{name}: it may not use {used}")
        elif used not in names and (dependency["source"] != REGISTRY or used.startswith("ferox-")):
            problems.append(f"{name}: {used} is neither a crate of Ferox nor from the registry")
        elif used in names and dependency["source"] is not None:
            problems.append(f"{name}: {used} has to come from this workspace")
    if package["publish"] != []:
        problems.append(f"{name}: it could be published")
    if tomllib.loads(Path(package["manifest_path"]).read_text(encoding="utf-8")).get("lints") != {"workspace": True}:
        problems.append(f"{name}: it does not take the lints of the workspace")
    return problems + code_problems(name, directory)


def replacement_problems(root: Path, members: set[str]) -> list[str]:
    """Whether something takes the place of a crate from the registry, also one that only another crate uses."""
    manifest = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))
    problems = [f"Cargo.toml: [{table}] would replace crates of the registry" for table in ("patch", "replace") if table in manifest]
    if not (root / "Cargo.lock").is_file():
        return problems + ["Cargo.lock is missing"]
    lock = tomllib.loads((root / "Cargo.lock").read_text(encoding="utf-8"))
    return problems + [f"Cargo.lock: {package['name']} {package['version']} is not from the registry" for package in lock.get("package", [])
                       if package.get("source") != REGISTRY and ("source" in package or package["name"] not in members)]


def workspace_problems(root: Path, inventory: dict, metadata: dict) -> list[str]:
    planned = {crate["name"]: crate for crate in inventory["crates"]}
    packages = {package["name"]: package for package in metadata["packages"]}
    problems = []
    for name, package in sorted(packages.items()):
        if name in planned:
            problems += member_problems(package, planned[name], root, set(planned))
        else:
            problems.append(f"{name}: it is not in the inventory")
    members = {Path(package["manifest_path"]).parent for package in packages.values()}
    problems += [f"{directory.relative_to(root)}: this directory is no member of the workspace"
                 for directory in sorted((root / "crates").iterdir()) if directory.is_dir() and directory not in members]
    # Cargo itself allows a circle that has a development dependency in it.
    problems += cycle({name: {used["name"] for used in package["dependencies"]} & set(packages)
                       for name, package in packages.items()})
    problems += replacement_problems(root, set(packages))
    toolchain = tomllib.loads((root / "rust-toolchain.toml").read_text(encoding="utf-8"))["toolchain"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", toolchain.get("channel", "")):
        problems.append("rust-toolchain.toml does not name one exact version")
    return problems


def main(root: Path) -> int:
    inventory = json.loads((root / "crates/inventory.json").read_text(encoding="utf-8"))
    problems = inventory_problems(inventory)
    if not problems:
        answer = subprocess.run(["cargo", "metadata", "--no-deps", "--format-version", "1"], cwd=root, stdout=subprocess.PIPE)
        if answer.returncode:  # cargo has said why
            return 1
        metadata = json.loads(answer.stdout)
        problems = workspace_problems(root, inventory, metadata)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    active = sorted(package["name"] for package in metadata["packages"])
    print(f"{len(active)} of {COUNT} planned crates are active: {', '.join(active)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[1]).resolve()))
