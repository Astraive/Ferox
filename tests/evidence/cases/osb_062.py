"""OSB-062: a build sees the declared settings and nothing else of the caller's environment."""
import subprocess
import sys

import evidence
from ferox_image import environment

ticket = evidence.Ticket(
    "OSB-062", "Sanitized environment comparison",
    limits=("The names of settings are shown, never values that came from the caller. The image workflow builds the image a "
            "second time under other settings, another umask and another time zone.",))
POLICY = "image/build-environment.json"
PREFERENCES = (
    {"HOME": "/home/one", "LANG": "en_US.UTF-8", "TZ": "America/New_York", "PATH": "/home/one/bin:/usr/bin", "EDITOR": "vi"},
    {"HOME": "/home/two", "LC_ALL": "tr_TR.UTF-8", "TAR_OPTIONS": "--mode=0777", "PYTHONPATH": "/home/two/lib",
     "PATH": "/opt/two:/usr/bin", "SOURCE_DATE_EPOCH": "1", "http_proxy": "http://user:secret@proxy.example"})


def settings(scope: str, inherited: dict) -> dict:
    """What scripts/build-iso.sh gets when it asks for its environment."""
    text = subprocess.run([sys.executable, "-I", "-B", evidence.ROOT / "scripts/build-job.py", "environment", scope],
                          env=inherited, check=True, capture_output=True, text=True).stdout
    return dict(line.split("=", 1) for line in text.split("\0") if line)


@ticket.reference("Ask for the environments of the script and of a stage as two users with different preferences.",
                  expected="The effective settings match the approved subset.",
                  require={"equal": {"host": True, "stage": True}, "leaked": []}, inputs=(POLICY,))
def two_users(work):
    seen = {scope: [settings(scope, inherited) for inherited in PREFERENCES] for scope in environment.SCOPES}
    policy = environment.decode((work / "build-environment.json").read_bytes())
    approved = {scope: {*parts.fixed, *parts.passed, *parts.required} for scope, parts in policy.items()}
    return {"equal": {scope: first == second for scope, (first, second) in seen.items()},
            "leaked": sorted(name for scope, both in seen.items() for one in both for name in one.keys() - approved[scope]),
            "effective": {scope: both[0] for scope, both in seen.items()},
            "notPassedOn": sorted({name for inherited in PREFERENCES for name in inherited} - {"HOME", "LANG", "PATH"})}


@ticket.contrasting("Ask a stage for a setting that is not declared, and leave out the one that has to be named.",
                    expected="Identify the missing explicit setting without dumping inherited values.",
                    require={"problems": [
                        {"code": "missing-setting", "path": "/SOURCE_DATE_EPOCH", "subject": "SOURCE_DATE_EPOCH", "related": []},
                        {"code": "undeclared-setting", "path": "/BUILD_FLAVOR", "subject": "BUILD_FLAVOR", "related": []}],
                        "valueShown": False}, inputs=(POLICY,))
def undeclared_setting(work):
    policy = environment.decode((work / "build-environment.json").read_bytes())
    inherited = {"BUILD_FLAVOR": "secret-flavor", "SOURCE_DATE_EPOCH": "12345"}
    problems, text = [], []

    def ask():
        try:
            environment.effective(policy["stage"], inherited, {"BUILD_FLAVOR": "secret-flavor"})
        except environment.Refusal as refusal:
            text.append(str(refusal))
            raise
    problems = evidence.refusals(ask)
    return {"problems": problems, "valueShown": "secret-flavor" in text[0] or "12345" in text[0]}
