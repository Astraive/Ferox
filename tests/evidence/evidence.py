"""Evidence records: run a ticket's cases on production code and keep what was observed.

docs/project/management/delivery/evidence-records.md explains how to add a ticket.
"""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import importlib.util
import json
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True  # keep the checkout clean
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RECORDS = HERE / "records"
PACKAGES = HERE / "packages"
sys.path.insert(0, str(ROOT / "image"))

from ferox_image.documents import Refusal, canonical_bytes, parse_json  # noqa: E402


@dataclass(frozen=True)
class Case:
    id: str
    role: str  # "reference" or "contrasting"
    situation: str
    expected: str
    require: dict
    inputs: tuple[str, ...]
    run: Callable[[Path], dict]


@dataclass
class Ticket:
    """One issue's deliverable. The two decorators add its cases."""
    id: str
    deliverable: str
    limits: tuple[str, ...]
    cases: list[Case] = field(default_factory=list)
    configuration: str = "Ferox repository tools on local fixtures; no image, virtual machine or hardware"

    def reference(self, situation: str, **options):
        return self._case("reference", situation, **options)

    def contrasting(self, situation: str, **options):
        return self._case("contrasting", situation, **options)

    def _case(self, role: str, situation: str, *, expected: str, require: dict, inputs: tuple[str, ...]):
        def add(run):
            if not require:
                raise ValueError(f"{self.id} {run.__name__} requires nothing, so it would always pass")
            if len({Path(name).name for name in inputs}) < len(inputs):
                raise ValueError(f"{self.id} {run.__name__} has two inputs of one name, and only one would be there")
            self.cases.append(Case(run.__name__.replace("_", "-"), role, situation, expected, require, inputs, run))
            return run
        return add


def load(directory: Path = HERE / "cases") -> list[tuple[Path, Ticket]]:
    """Import every case file. Each defines one ticket, and is named after it."""
    found = []
    for path in sorted(directory.glob("*.py")):
        ticket = import_file(path).ticket
        if ticket.id.lower().replace("-", "_") != path.stem:
            raise ValueError(f"{path.name} holds {ticket.id}")
        check_roles(ticket)
        found.append((path, ticket))
    return found


def load_packages(directory: Path = PACKAGES) -> list[tuple[Path, tuple[Ticket, ...]]]:
    """Import every package file: the tickets of one work package, which share one record beside the file."""
    found = []
    for path in sorted(directory.glob("*.py")):
        tickets = import_file(path).tickets
        if len({ticket.id for ticket in tickets}) < len(tickets):
            raise ValueError(f"{path.name} has one ticket twice")
        for ticket in tickets:
            check_roles(ticket)
        found.append((path, tickets))
    return found


def import_file(path: Path):
    spec = importlib.util.spec_from_file_location(f"evidence_case_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_roles(ticket: Ticket) -> None:
    if {case.role for case in ticket.cases} != {"reference", "contrasting"}:
        raise ValueError(f"{ticket.id} needs a reference and a contrasting case")


def digests(directory: Path) -> dict[str, str]:
    return {path.relative_to(directory).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*")) if path.is_file()}


def observe(case: Case) -> dict:
    """Run one case in a directory of its own that holds nothing but copies of its inputs."""
    with tempfile.TemporaryDirectory(prefix="ferox-evidence-") as directory:
        work = Path(directory)
        for name in case.inputs:
            source = ROOT / name
            if source.is_dir():
                shutil.copytree(source, work / source.name)
            else:
                shutil.copyfile(source, work / source.name)
        before = digests(work)
        # The repository path of each input: a case sees only the last part of the names in its list.
        places = {Path(name).name: Path(name).parent for name in case.inputs}
        inputs = {(places[path.split("/")[0]] / path).as_posix(): digest for path, digest in before.items()}
        # Through JSON, so that a fresh observation compares equal to a recorded one.
        observed = json.loads(canonical_bytes(case.run(work)))
        after = digests(work)
    require = json.loads(canonical_bytes(case.require))
    # As text, because in Python true equals 1, and 1 equals 1.0.
    met = all(key in observed and canonical_bytes(observed[key]) == canonical_bytes(value)
              for key, value in require.items())
    return {
        "id": case.id, "role": case.role, "situation": case.situation,
        "inputs": inputs, "outputs": {name: digest for name, digest in after.items() if before.get(name) != digest},
        "expected": case.expected, "required": require, "observed": observed, "verdict": "Pass" if met else "Fail",
    }


def record(path: Path, ticket: Ticket) -> dict:
    return {
        "schemaVersion": 1,
        "kind": "ferox-evidence-record",
        "criterionId": ticket.id,
        "deliverable": ticket.deliverable,
        "target": {"id": "repository-tools", "modality": "synthetic", "configuration": ticket.configuration},
        "procedure": {"id": path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name,
                      "revision": sha256(path.read_bytes()).hexdigest()},
        "cases": [observe(case) for case in ticket.cases],
        "limitations": list(ticket.limits),
    }


def record_path(ticket: Ticket) -> Path:
    return RECORDS / f"{ticket.id.lower()}.json"


def package_record(path: Path, tickets: tuple[Ticket, ...]) -> dict:
    return {"schemaVersion": 1, "kind": "ferox-evidence-package", "package": package_path(path).stem,
            "tickets": [record(path, ticket) for ticket in tickets]}


def package_path(path: Path) -> Path:
    return path.with_name(f"{path.stem.replace('_', '-')}.json")


def spell(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def receipts(result: Mapping, revision: str, captured_at: str, pointer: str) -> list[dict]:
    """One verification receipt v1.0 for each case of a fresh record, tied to a commit and a time.

    The pointer names the cases in the committed record.
    """
    return [{
        "schemaVersion": "1.0",
        "criterionId": f"{result['criterionId']}/{case['id']}",
        "source": {"revision": revision},
        "subject": {"kind": "fixture", "identity": f"canonical digest list of {', '.join(case['inputs'])}",
                    "sha256": sha256(canonical_bytes(case["inputs"])).hexdigest()},
        "target": result["target"],
        "procedure": result["procedure"],
        "observation": {
            "capturedAt": captured_at, "verdict": case["verdict"],
            "evidencePointer": f"{pointer}/{number}",
            "result": f"{case['situation']} Expected: {case['expected']} "
                      f"Observed: {canonical_bytes(case['observed']).decode()}",
            "limitations": result["limitations"],
        },
    } for number, case in enumerate(result["cases"])]


# Helpers for case files.

def refusals(action: Callable[[], object]) -> list[dict]:
    """The stable part of each diagnostic that an action ends with; an empty list means it was accepted."""
    try:
        action()
    except Refusal as refusal:
        return [{"code": item.code, "path": item.path, "subject": item.subject, "related": item.related}
                for item in refusal.diagnostics]
    return []


def changed(source: Path, name: str, edit: Callable[[dict], object]) -> bytes:
    """Save an edited copy of a JSON input beside it, so that its digest is recorded as an output."""
    value = parse_json(source.read_bytes())
    edit(value)
    source.with_name(name).write_text(spell(value), encoding="utf-8")
    return source.with_name(name).read_bytes()
