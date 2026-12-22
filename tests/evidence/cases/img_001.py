"""IMG-001: the pinned inputs become one manifest, or a clear failure and no manifest."""
import io
import json
import subprocess
import sys
import tarfile

import evidence
from ferox_image.documents import parse_json
from ferox_image.lock import closure, decode, serialize
from ferox_image.resolve import build_lock

ticket = evidence.Ticket(
    "IMG-001", "Locked manifest of the approved image inputs",
    limits=("The fixture snapshot is made up. pacman's resolution is given as a list here; the workflow "
            "check-image-lock.yml repeats the real one with pacman and the pinned Arch indexes.",
            "Provenance is what the pinned index says about a package. The build checks package bytes and signatures.",
            "Every redistribution disposition is unreviewed. No review is claimed."))
FIXTURE = "tests/evidence/fixtures/pinned-inputs"
REQUESTED = {"build": ("archiso", "archlinux-keyring"), "image": ("editor",)}
RESOLVED = {"build": ["core/bash", "extra/term-libs", "core/archiso", "core/archlinux-keyring"],
            "image": ["core/bash", "extra/term-libs", "extra/editor"]}
RECIPE = {"revision": "git-sha1:" + "1" * 40, "digest": "sha256:" + "2" * 64}


def indexes(work) -> dict[str, bytes]:
    """Pack the readable entries as pacman indexes. The inputs file pins the digests of these exact bytes."""
    contents = {}
    for repository, entries in parse_json((work / "pinned-inputs/index-entries.json").read_bytes()).items():
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name, text in entries.items():
                member = tarfile.TarInfo(f"{name}/desc")
                member.size = len(text.encode())
                archive.addfile(member, io.BytesIO(text.encode()))
        contents[repository] = stream.getvalue()
    return contents


def make(work, inputs: dict):
    return build_lock(inputs, indexes(work), REQUESTED, RESOLVED, RECIPE, "Required DatabaseOptional")


@ticket.reference("Expand the approved fixture twice.",
                  expected="Both runs give the same concrete input set; each input has provenance and a disposition.",
                  require={"sameBytes": True, "withoutProvenance": [], "dispositions": ["unreviewed"]},
                  inputs=(FIXTURE,))
def approved_inputs(work):
    inputs = parse_json((work / "pinned-inputs/inputs.json").read_bytes())
    runs = [serialize(make(work, inputs)) for _ in range(2)]
    (work / "inputs.lock.json").write_bytes(runs[0])
    lock = decode(runs[0])
    return {"sameBytes": runs[0] == runs[1], "identity": lock.identity, "recipe": lock.recipe.revision,
            "packages": {package.key: package.digest for package in lock.packages},
            "withoutProvenance": [package.key for package in lock.packages
                                  if not (package.repository and package.base and package.digest)],
            "dispositions": sorted({item.redistribution for item in (*lock.artifacts, *lock.packages)})}


@ticket.reference("Read the committed lock beside the pinned inputs that the real build uses.",
                  expected="The lock names the same snapshot, bootstrap and archiso, and nothing it does not need.",
                  require={"sameSnapshot": True, "sameBootstrap": True, "sameArchiso": True, "unneeded": [],
                           "architecture": "x86_64"},
                  inputs=("image/inputs.json", "image/inputs.lock.json"))
def committed_lock(work):
    inputs = parse_json((work / "inputs.json").read_bytes())
    lock = decode((work / "inputs.lock.json").read_bytes())
    archiso = next(package for package in lock.packages if (package.target, package.name) == ("build", "archiso"))
    bootstrap, = lock.artifacts
    pins = [(index["repository"], index["url"], f"sha256:{index['sha256']}") for index in inputs["snapshot"]["indexes"]]
    return {"identity": lock.identity, "architecture": lock.architecture, "recipe": lock.recipe.revision,
            "sameSnapshot": pins == [(index.repository, index.locator, index.digest)
                                     for index in lock.snapshot.indexes],
            "sameBootstrap": bootstrap.digest == f"sha256:{inputs['bootstrap']['sha256']}",
            "sameArchiso": (archiso.filename, archiso.digest)
            == (inputs["archiso"]["filename"], f"sha256:{inputs['archiso']['sha256']}"),
            "packages": {target: len(closure(lock, target)) for target in lock.requested},
            "unneeded": [package.key for package in lock.packages if package not in closure(lock, package.target)],
            "dispositions": sorted({item.redistribution for item in (*lock.artifacts, *lock.packages)})}


@ticket.contrasting("Leave out the snapshot; let the core index follow a moving address; ask for the latest bootstrap.",
                    expected="Each causes a clear failure and no output appears.",
                    require={
                        "missingSnapshot": {
                            "exit": 1, "output": False,
                            "error": "ERROR: /snapshot: missing-identity: there is no fixed identity to use"},
                        "movingSource": {
                            "exit": 1, "output": False,
                            "error": "ERROR: /snapshot/indexes/0/locator: moving-locator: the address has no "
                                     "directory 2026/01/02, so its content can move (index:core)"},
                        "movingBootstrap": {
                            "exit": 1, "output": False,
                            "error": "ERROR: /bootstrap/version: invalid-value: 'latest' is not well formed "
                                     "(artifact:bootstrap)"},
                    },
                    inputs=(FIXTURE,))
def unpinned_inputs(work):
    edits = {"missingSnapshot": lambda inputs: inputs.pop("snapshot"),
             "movingSource": lambda inputs: inputs["snapshot"]["indexes"][0].update(
                 url="https://archive.example.invalid/latest/core.db"),
             "movingBootstrap": lambda inputs: inputs["bootstrap"].update(
                 release="latest", url="https://archive.example.invalid/latest/bootstrap.tar.zst",
                 signatureUrl="https://archive.example.invalid/latest/bootstrap.tar.zst.sig")}
    result = {}
    for name, edit in edits.items():
        evidence.changed(work / "pinned-inputs/inputs.json", f"{name}.json", edit)
        run = subprocess.run([sys.executable, "-B", evidence.ROOT / "scripts/lock-image-inputs.py", "write",
                              "--inputs", work / f"pinned-inputs/{name}.json", "--indexes", work,
                              "--output", work / "out.json"], capture_output=True, text=True, check=False)
        result[name] = {"exit": run.returncode, "error": run.stderr.strip(), "output": (work / "out.json").exists()}
    return result


@ticket.contrasting("Pin an index whose editor package is for another architecture.",
                    expected="The conflicting value is named, and there is no lock.",
                    require={"refused": [{"code": "conflicting-architecture", "path": "/packages/6/architecture",
                                          "subject": "image:extra/editor", "related": []}]}, inputs=(FIXTURE,))
def inconsistent_architecture(work):
    entries = work / "pinned-inputs/index-entries.json"
    text = entries.read_text().replace("editor-9-1-x86_64", "editor-9-1-aarch64")
    value = json.loads(text)
    value["extra"]["editor-9-1"] = value["extra"]["editor-9-1"].replace("%ARCH%\nx86_64", "%ARCH%\naarch64")
    entries.write_text(evidence.spell(value), encoding="utf-8")
    inputs = parse_json((work / "pinned-inputs/inputs.json").read_bytes())
    for index in inputs["snapshot"]["indexes"]:
        index["sha256"] = evidence.sha256(indexes(work)[index["repository"]]).hexdigest()
    return {"refused": evidence.refusals(lambda: make(work, inputs))}
