#!/usr/bin/env python3
"""Let Ferox ask the real Scud of one revision, in a root that is thrown away, and watch the root from outside.

    sudo python3 -B crates/ferox-updates/tests/arch-root/pinned_scud.py \\
        --source ~/scud --scud ~/scud/target/release/scud --tests target/debug/deps/provider_transcript-... --out out

The root is the pinned Arch root of Scud's own tests: a directory on this computer with its own mounts and no network. Nothing
is installed by Scud. Writes one receipt for each case to --out and prints them.
Exit status: 0 Pass, 1 Fail, 2 Not run, because something that this needs is not there.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

CRATES = Path(__file__).resolve().parents[3]
INTERFACE = CRATES / "ferox-scud/interfaces/scud.json"
TEST = "the_real_scud_of_one_revision_answers_the_same"
STATE = "root/ferox-state"  # the one place where Scud keeps what it saw
ROOT_LIMIT = "A directory with the packages of Arch Linux on an Ubuntu kernel. No virtual machine, no installed Ferox and no hardware."
KEY_LIMIT = "The decision that admits this build of Scud was signed with a key of the test. Nobody has approved a real one."


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def git(directory: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", directory, *arguments], check=True, capture_output=True, text=True).stdout.strip()


def gaps(source: Path, scud: Path, tests: Path) -> list[str]:
    """What is missing for a run with the real program. Nothing else is taken in its place."""
    pinned = json.loads(INTERFACE.read_text(encoding="utf-8"))["extensions"]["revision"]
    found = []
    if not (source / "tests/arch-root/arch_root.py").is_file():
        found.append("Scud's source, which has the pinned root")
    elif (revision := git(source, "rev-parse", "HEAD")) != pinned:
        found.append(f"Scud's source at {pinned}; this is {revision}")
    if not os.access(scud, os.X_OK) or not scud.is_file():
        found.append(f"the build of Scud at {pinned}")
    if not tests.is_file():
        found.append("the built test of Ferox")
    if not found and os.geteuid():
        found.append("root, to make the mounts of the disposable root")
    return found


def seen(root: Path) -> dict:
    """Every file of the root but Scud's own state: its kind, mode, owner, time and content."""
    found = {}
    for directory, names, files in os.walk(root):
        place = Path(directory)
        if place == root:
            names[:] = [name for name in names if name not in ("proc", "dev", "sys", "tmp", "run")]
        names[:] = [name for name in names if str((place / name).relative_to(root)) != STATE]
        for path in [place / name for name in names + files]:
            info = path.lstat()
            content = os.readlink(path) if path.is_symlink() else sha256(path) if path.is_file() else None
            found[str(path.relative_to(root))] = (info.st_mode, info.st_uid, info.st_gid, info.st_mtime_ns, content)
    # Making the place for the state changes the time of the directory around it.
    found.pop("root", None)
    return found


def receipt(args, criterion: str, verdict: str, subject: dict, result: str, limits: list[str], rationale: str = "") -> bool:
    run = os.environ.get("GITHUB_RUN_ID")
    pointer = (f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run}, attempt "
               f"{os.environ['GITHUB_RUN_ATTEMPT']}, job log") if run else "the output of this run"
    observation = {"capturedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": verdict,
                   "evidencePointer": pointer, "result": result, "limitations": limits}
    if rationale:
        observation["rationale"] = rationale
    document = {
        "schemaVersion": "1.0", "criterionId": criterion, "source": {"revision": git(CRATES, "rev-parse", "HEAD")},
        "subject": subject,
        "target": {"id": "scud-arch-root", "modality": "synthetic",
                   "configuration": "Scud's pinned Arch root, unpacked and entered with unshare on a hosted runner, without a network"},
        "procedure": {"id": Path(__file__).name, "revision": sha256(Path(__file__))}, "observation": observation}
    args.out.mkdir(parents=True, exist_ok=True)
    name = criterion.lower().replace("/", "-")
    (args.out / f"{name}-receipt.json").write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{verdict}: {criterion}\nRECEIPT {json.dumps(document, ensure_ascii=False)}", flush=True)
    return verdict == "Pass"


def verdict(checks: dict[str, bool]) -> tuple[str, str]:
    failed = [name for name, passed in checks.items() if not passed]
    return ("Fail", f"not as expected: {', '.join(failed)}") if failed else ("Pass", "")


def run(args) -> bool:
    sys.path.insert(0, str(args.source / "tests/arch-root"))
    from arch_root import disposable, enter, load, prepare  # of the pinned revision of Scud
    from run import package

    revision, digest = git(args.source, "rev-parse", "HEAD"), sha256(args.scud)
    with tempfile.TemporaryDirectory(prefix="ferox-scud-root-") as directory:
        work = Path(directory)
        target = load()
        sealed = prepare(target, work)
        for name, program in (("scud", args.scud), ("ferox-test", args.tests)):
            (sealed / "opt").mkdir(exist_ok=True)
            shutil.copy2(program, sealed / "opt" / name)
        with disposable(sealed, work) as root:
            # Somebody had these before Scud came: one was asked for, and one is only needed.
            asked = package(root, "ferox-asked-for", "1-1", "depend = ferox-needed")
            needed = package(root, "ferox-needed", "2:1.0+r1-1")
            enter(root, "pacman", "--noconfirm", "-U", "--asdeps", needed)
            enter(root, "pacman", "--noconfirm", "-U", asked)
            version = enter(root, "/opt/scud", "--version").stdout.strip()
            native = {reason: enter(root, "pacman", option).stdout.split()
                      for reason, option in (("explicit", "-Qqe"), ("dependency", "-Qqd"))}
            (root / STATE).mkdir()
            before = seen(root)
            done = enter(root, "env", "SCUD=/opt/scud", f"SCUD_STATE=/{STATE}", f"SCUD_REVISION={revision}",
                         f"SCUD_DIGEST=sha256:{digest}", "/opt/ferox-test", "--ignored", "--exact", TEST, "--nocapture",
                         check=False)
            after = seen(root)
            written = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
            # The same look does see a change.
            enter(root, "touch", "/etc/pacman.conf")
            notices = "etc/pacman.conf" in {path for path, what in seen(root).items() if after.get(path) != what}
        print(done.stdout + done.stderr, flush=True)
        line = next((line for line in done.stdout.splitlines() if "TRANSCRIPT " in line), None)
        transcript = json.loads(line.split("TRANSCRIPT ", 1)[1]) if line else {}

    subject = {"kind": "source", "identity": f"Scud {revision}, {version}", "sha256": digest}
    comparison, doubtful = transcript.get("comparison", {}), transcript.get("doubtful", {})
    checks = {
        "the conversation": done.returncode == 0 and bool(line),
        "the version names the revision": revision.startswith(re.sub(r".*revision ([0-9a-f]+).*", r"\1", version)),
        "the program": transcript.get("program") == f"sha256:{digest}",
        "no write outside of Scud's state": not written,
        "a write is noticed": notices,
        "execution is held": [hold.get("name") for hold in transcript.get("executionHeldFor", [])] == ["scoped-cancel"],
        "nothing was applied": transcript.get("receipts") == [],
    }
    result, reason = verdict(checks)
    good = receipt(args, "OSI-190/pinned-provider", result, subject,
                   f"A test program of Ferox with the SHA-256 {sha256(args.tests)} asked {version} through its client and compared the answers with the written conversation in "
                   f"provider-transcript/expected.json. Observed: {json.dumps(transcript.get('conversation'))}. Paths of the root "
                   f"that are different afterwards: {written}. Checks: {json.dumps(checks)}", [ROOT_LIMIT, KEY_LIMIT], reason)
    checks = {
        "pacman's own word on who was asked for": comparison.get("keptExplicit") == sorted(native["explicit"]),
        "the needed ones": comparison.get("dependencies") == sorted(native["dependency"]),
        "no removal is offered in doubt": (
            [difference["package"] for difference in doubtful.get("differences", [])], doubtful.get("unknownReason"),
            doubtful.get("mayOfferCleanup")) == (["ferox-asked-for", "ferox-needed"], ["ferox-needed"], False),
        "both made-up packages": "ferox-asked-for" in native["explicit"] and "ferox-needed" in native["dependency"],
        "no difference": comparison.get("differences") == [] and comparison.get("unknownReason") == [],
        "no write outside of Scud's state": not written,
    }
    result, reason = verdict(checks)
    return receipt(args, "BRG-013/first-comparison", result, subject,
                   f"pacman lists {len(native['explicit'])} packages that somebody asked for and {len(native['dependency'])} that "
                   f"others need, with ferox-asked-for and ferox-needed among them, which were there before Scud. Ferox compared "
                   f"pacman's files with Scud's inventory: {len(comparison.get('keptExplicit', []))} and "
                   f"{len(comparison.get('dependencies', []))}, sources {comparison.get('native')} and {comparison.get('provider')}. "
                   f"Then the test left out one reason of Scud's answer and changed one architecture: "
                   f"{json.dumps(doubtful.get('differences'))}. Checks: {json.dumps(checks)}",
                   [ROOT_LIMIT, "The second answer was changed by the test. Scud never gave it.", "No profile exists yet, so none could claim a package."], reason) and good


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("--source", "--scud", "--tests", "--out"):
        parser.add_argument(name, type=Path, required=True)
    args = parser.parse_args()
    if missing := gaps(args.source, args.scud, args.tests):
        receipt(args, "OSI-190/pinned-provider", "Not run", {"kind": "source", "identity": "no build of Scud"},
                "The real program was not started, and nothing was started in its place.",
                ["The test with a stand-in shows only what the adapter of Ferox does. It does not take the place of this one."],
                f"missing: {'; '.join(missing)}. The ticket stays on hold.")
        return 2
    return 0 if run(args) else 1


if __name__ == "__main__":
    sys.exit(main())
