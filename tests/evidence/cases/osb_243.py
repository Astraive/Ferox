"""OSB-243: an image has an identity only after its writer has finished."""
import gzip
import importlib.util
import json
import shutil
import subprocess
from types import SimpleNamespace

import evidence
from ferox_image.documents import sha256
from ferox_image.workspace import Job

ticket = evidence.Ticket(
    "OSB-243", "Closed-file digest receipt",
    limits=("A file of a few bytes stands for the ISO. The receipt comes from image/build_records.py, which every build calls.",
            "The stage boundary stops the writer. The receipt cannot see whether some other process still has the file open."))
STAGES = "image/build-stages.json"


def records():
    spec = importlib.util.spec_from_file_location("build_records", evidence.ROOT / "image/build_records.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def job(work, completed: tuple[str, ...], closed: bytes):
    """The records of a build that got through these stages. The medium and its two readbacks are of the closed file."""
    directory = work / "job"
    (directory / "root").mkdir(parents=True)

    def save(name: str, value: dict) -> None:
        path = directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(value))
    identity = {"digest": sha256(closed), "bytes": len(closed)}
    table = json.loads((work / "build-stages.json").read_bytes())["stages"]
    save("inputs/admission.json", {"lock": "small", "policy": "small", "inputs": []})
    save("plan.json", {"rows": [{"row": "x86_64-bios"}]})
    save("tools.json", {use: {name: f"{name} 1" for row in table.values() for name in row[use]} for use in ("host", "buildRoot")})
    save("acquisition.json", {"observations": []})
    save("build/payload.json", {key: {} for key in ("frozen", "paths", "objects", "packed", "readBack", "settings")})
    save("authoring.json", {"kind": "ferox-medium-authoring", "schemaVersion": 1, "iso": identity, "identity": {}, "transports": [],
                            "payload": {}, "volume": {}})
    state = Job(directory, "small", {}, "small", {})
    state.save()
    for stage in completed:
        state = state.complete(stage)
    (directory / "packages.lock.json").write_text(json.dumps({"packages": [
        {"name": "linux", "version": "1"}, {"name": "intel-ucode", "version": "1"}], "buildEnvironment": []}))
    (directory / "contents.json.gz").write_bytes(gzip.compress(json.dumps({
        "kind": "ferox-image-contents", "schemaVersion": 1, "image": {"filename": "small.iso", **identity},
        "root": {"identity": "small", "paths": {}}, "media": {"identity": "small"}}).encode()))
    return directory


def receipt(work, completed, written: bytes, closed: bytes) -> dict:
    """Ask for the receipt. Returns the image part of it, or why there is none."""
    directory, iso, output = job(work, completed, closed), work / "small.iso", work / "build-receipt.json"
    iso.write_bytes(written)
    module = records()
    error = None
    try:
        module.write_receipt(SimpleNamespace(
            iso=iso, job=directory, label="SMALL", epoch=1, lock=directory / "packages.lock.json", contents=directory / "contents.json.gz",
            revision="0" * 40, modified="no", output=output), json.loads((evidence.ROOT / "image/inputs.json").read_bytes()))
    except module.RecordError as problem:
        error = str(problem)
    image = json.loads(output.read_bytes())["image"] if output.exists() else None
    digest = subprocess.run(["sha256sum", iso], check=True, capture_output=True, text=True).stdout.split()[0]
    for path in (iso, output):
        path.unlink(missing_ok=True)
    shutil.rmtree(directory)
    return {"image": image, "refused": error, "sha256sum": digest}


CLOSED = b"the bytes of a closed image\n"


@ticket.reference("Finish every stage, close the file, and make its receipt. sha256sum reads the file once more.",
                  expected="Record the byte length, algorithm and full observed digest.",
                  require={"sizeBytes": len(CLOSED), "digits": 64, "sameAsSha256sum": True, "refused": None}, inputs=(STAGES,))
def closed_file(work):
    seen = receipt(work, ("inputs", "prepare", "build"), CLOSED, CLOSED)
    return {"sizeBytes": seen["image"]["sizeBytes"], "digits": len(seen["image"]["sha256"]), "algorithm": "sha256",
            "sameAsSha256sum": seen["image"]["sha256"] == seen["sha256sum"], "refused": seen["refused"], "image": seen["image"]}


@ticket.contrasting("Ask while the stage that writes the image is not complete. Then offer a file that is shorter than the one that was read back.",
                    expected="Refuse final identity until the artifact is complete.",
                    require={"unfinishedStage": [None, "the job does not have the ordered completed stages and their seals"],
                             "partOfTheFile": [None, "the authoring record does not describe the staged ISO's bytes"]}, inputs=(STAGES,))
def writer_at_work(work):
    stage = receipt(work, ("inputs", "prepare"), CLOSED, CLOSED)
    part = receipt(work, ("inputs", "prepare", "build"), CLOSED[:-5], CLOSED)
    return {"unfinishedStage": [stage["image"], stage["refused"]], "partOfTheFile": [part["image"], part["refused"]]}
