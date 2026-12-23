"""A miniature build on the job code of the real one: the same directories, boundaries and promotion, with small files.

As a program it is one such build. --stop kills it at a point, without any chance to clean up, as a power cut would.
"""
from collections.abc import Callable
from pathlib import Path
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

FIXTURE = "tests/evidence/fixtures/small-build"
RESULT = ("image.bin", "receipt.json")
POINTS = ("after-inputs", "after-prepare", "in-build", "payload-only", "before-promotion")

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "image"))

from ferox_image import workspace  # noqa: E402
from ferox_image.documents import Refusal, sha256  # noqa: E402
from ferox_image.lock import decode  # noqa: E402


class Lab:
    """A directory with a repository in small, a work directory and outputs. It is not part of the record."""

    def __init__(self, work: Path):
        self.fixture = work / "small-build/repository"

    def __enter__(self):
        self.root = Path(tempfile.mkdtemp(prefix="ferox-builds-")).resolve()
        self.repository, self.work = self.root / "repository", self.root / "work"
        shutil.copytree(self.fixture, self.repository)
        self.work.mkdir()
        return self

    def __exit__(self, *arguments):
        shutil.rmtree(self.root)

    def change(self, name: str, edit: Callable[[str], str]) -> None:
        file = self.repository / name
        file.write_text(edit(file.read_text(encoding="utf-8")), encoding="utf-8")

    def change_lock(self, edit: Callable[[dict], object]) -> None:
        lock = json.loads((self.repository / "image/inputs.lock.json").read_bytes())
        edit(lock)
        (self.repository / "image/inputs.lock.json").write_text(json.dumps(lock), encoding="utf-8")

    def start(self, output: str, *options: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, "-I", "-B", __file__, self.repository, self.work, self.root / output, *options],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def run(self, output: str, *options: str) -> dict:
        return self.outcome(self.start(output, *options))

    def outcome(self, process: subprocess.Popen) -> dict:
        text, _ = process.communicate(timeout=60)
        return {"ended": "killed" if process.returncode == -signal.SIGKILL else "whole" if process.returncode == 0 else "refused",
                "trace": text.replace(str(self.root), "").splitlines()}

    def files(self, output: str) -> list[str]:
        directory = self.root / output
        return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []

    def receipt(self, output: str) -> dict:
        return json.loads((self.root / output / "receipt.json").read_bytes())

    def places(self) -> list[str]:
        """What is at the top of the lab beside the repository and WORK, with random endings cut."""
        return sorted({path.name.split(".part-")[0] + (".part-*" if ".part-" in path.name else "")
                       for path in self.root.iterdir()} - {"repository", "work"})

    def jobs(self) -> list[dict]:
        """The job directories in WORK, with what they still hold."""
        return [{"stages": sorted(name for name in workspace.STAGES.values() if (path / name).exists()),
                 "completed": list(workspace.load(path).completed), "logs": sorted(log.name for log in path.glob("*.log"))}
                for path in sorted(self.work.glob("job-*"), key=lambda path: path.stat().st_ctime_ns)]


def build(repository: Path, work: Path, output: Path, resume: bool, stop: str, meet: Path | None) -> None:
    def point(name: str) -> None:
        if name == stop:
            print(f"stopped {name}", flush=True)
            os.kill(os.getpid(), signal.SIGKILL)

    def say(line: str) -> None:
        print(line, flush=True)

    lock = decode((repository / "image/inputs.lock.json").read_bytes())
    workspace.lay_out(repository, work, output)
    job = workspace.open_job(work, workspace.components(repository, lock), resume, say)
    if job.next == "inputs":
        say("stage inputs")
        (job.directory / "inputs").mkdir()
        (job.directory / "inputs/list").write_text("".join(f"{package.key} {package.digest}\n" for package in lock.packages))
        job = job.complete("inputs")
        point("after-inputs")
    if job.next == "prepare":
        say("stage prepare")
        shutil.copytree(repository / "image/profile", job.directory / "root")
        job = job.complete("prepare")
        point("after-prepare")
    if job.next == "build":
        say("stage build")
        made = job.directory / "build"
        made.mkdir()
        (made / "assembly.log").write_text(f"assembling {output.name}\n")
        (made / "image.bin").write_text("unfinished")
        point("in-build")
        if meet:  # wait until the other build is here as well
            (meet / output.name).touch()
            while len(list(meet.iterdir())) < 2:
                time.sleep(0.01)
        (made / "image.bin").write_bytes(b"".join(file.read_bytes() for file in (job.directory / "inputs/list",
                                                                                 job.directory / "root/motd")))
        job = job.complete("build")
    part = workspace.staged(output)
    shutil.copyfile(job.directory / "build/image.bin", part / "image.bin")
    point("payload-only")
    image = sha256((part / "image.bin").read_bytes())
    (part / "receipt.json").write_text(json.dumps({"job": job.identity, "image": image, "resumed": job.resumed}))
    (part / "SHA256SUMS").write_text("".join(f"{sha256((part / name).read_bytes())[7:]}  {name}\n" for name in RESULT))
    point("before-promotion")
    workspace.promote(part, output, RESULT)
    shutil.rmtree(job.directory)
    say("promoted")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repository", "work", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--stop", choices=POINTS, default="")
    parser.add_argument("--meet", type=Path)
    args = parser.parse_args()
    try:
        build(args.repository, args.work, args.output, args.resume, args.stop, args.meet)
    except Refusal as refusal:
        for item in refusal.diagnostics:
            print(f"{item.code} ({item.subject})")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
