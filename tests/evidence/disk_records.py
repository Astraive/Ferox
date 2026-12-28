"""Made-up disk records for evidence cases, and the answer of ferox-plan as a graph in plain lines."""
from copy import deepcopy
from pathlib import Path
import functools
import json
import os
import subprocess

import evidence
from ferox_image.documents import parse_json

BASE = "tests/evidence/fixtures/disk-records/two-disks.json"
CONFIGURATION = "ferox-plan, built from this checkout, on made-up records of disks; no image, virtual machine or hardware"
WHOLE = ("disk", "multipath")


@functools.cache
def program() -> str:
    """The program under test. Cargo says where it put it."""
    built = subprocess.run(["cargo", "build", "--quiet", "--locked", "--package", "ferox-installer", "--bin", "ferox-plan",
                            "--message-format", "json"], cwd=evidence.ROOT, check=True, stdout=subprocess.PIPE, text=True)
    found = [json.loads(line).get("executable") for line in built.stdout.splitlines()]
    return next(path for path in found if path)


def ferox_plan(work: Path, *arguments: str) -> tuple[int, str, str]:
    done = subprocess.run([program(), *arguments], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          env=os.environ | {"LC_ALL": "C"})
    return done.returncode, done.stdout, done.stderr


def known(value):
    return {"state": "known", "value": value}


def unknown(reason):
    return {"state": "unknown", "reason": reason}


class Records:
    """An editable copy of the base records. Whatever is changed is changed in both looks, unless it says which."""

    def __init__(self, work: Path):
        self.data = parse_json((work / Path(BASE).name).read_bytes())

    def looks(self, *names):
        return [self.data[name] for name in names or ("before", "after")]

    def change(self, name, /, *looks, **fields):
        for blocks in self.looks(*looks):
            next(block for block in blocks if block["name"] == name).update(deepcopy(fields))

    def content(self, name, **properties):
        for blocks in self.looks():
            next(block for block in blocks if block["name"] == name)["content"]["value"].update(properties)

    def remove(self, name, *looks):
        for blocks in self.looks(*looks):
            blocks[:] = [block for block in blocks if block["name"] != name]

    def add(self, like, name, number, /, *looks, **fields):
        """Another device, like one that is there."""
        for blocks in self.looks(*looks):
            block = deepcopy(next(block for block in blocks if block["name"] == like))
            blocks.append(block | {"name": name, "number": number} | deepcopy(fields))

    def mapped(self, name, number, /, *lower, **fields):
        """A device of the device mapper on others, as both sides say it."""
        self.add("sda1", name, number, **{
            "place": f"/devices/virtual/block/{name}", "class": "virtual", "partition": None, "slaves": known(list(lower)),
            "holders": known([]), "claimed": None, "aliases": {}, "content": known({}), "serial": None} | fields)
        for blocks in self.looks():
            for block in blocks:
                if block["number"] in lower:
                    block["holders"]["value"].append(number)

    def loop(self, shows, name="loop0", number="7:0"):
        """A loop device. As on a real kernel, no side lists it as a holder."""
        self.mapped(name, number, shows=shows, place=f"/devices/virtual/block/{name}")

    def mount(self, *rows):
        self.data["mounts"]["value"] += "".join(f"{row}\n" for row in rows)

    def save(self, work: Path, name: str) -> str:
        (work / name).write_text(evidence.spell(self.data), encoding="utf-8")
        return name


def inventory(work: Path, records: Records, name: str) -> tuple[int, dict]:
    status, output, said = ferox_plan(work, "disks", "--json", "--records", records.save(work, name))
    if not output:
        raise RuntimeError(said)
    return status, json.loads(output)


def value(fact, show=str) -> str:
    return show(fact["value"]) if fact["state"] == "known" else f"{fact['state']}: {fact['reason']}"


def capacity(size) -> str:
    return f"{size['sectors']} x {size['sectorBytes']} = {size['bytes']} bytes, from {size['source']}"


def graph(answer: dict) -> list[str]:
    """Every node and edge of an inventory in one line, sorted. What is unknown keeps its reason."""
    lines = []
    for device in answer["devices"]:
        number = device["number"]
        lines.append(f"{number} {device['class']}, {value(device['capacity'], capacity)}")
        lines += [f"{number} rests on {lower}" for lower in device["restsOn"]]
        if device["class"] in WHOLE:
            lines += [f"{number} not usable: {reason['code']} ({reason['subject']})" for reason in device["reasons"]]
    for number, one in enumerate(answer["fileSystems"], 1):
        whole = "complete" if one["complete"] else "incomplete"
        lines.append(f"{one['kind']} {one['id']} on {', '.join(one['members'])}, needs {value(one['expectedMembers'])}, {whole}")
    for one in answer["mounts"]:
        mount = one["mount"]
        lines.append(f"mount {mount['id']} of {mount['root']} at {mount['target']} on {value(one['backing'])}")
    lines += [f"no disk usable: {reason['code']} ({reason['subject']})" for reason in answer["held"]]
    lines += [f"unreadable: {row['list']}, line {row['line']}: {row['reason']}" for row in answer["unreadableRows"]]
    lines += [f"{number} indeterminate" for number in answer["indeterminate"]]
    return sorted(lines)


def difference(reference: dict, other: dict) -> dict:
    """What two graphs do not share."""
    one, two = graph(reference), graph(other)
    return {"gone": [line for line in one if line not in two], "new": [line for line in two if line not in one]}


def untouched(work: Path) -> bool:
    """That the records from the repository are as they were. ferox-plan gets a copy to read."""
    return (work / Path(BASE).name).read_bytes() == (evidence.ROOT / BASE).read_bytes()
