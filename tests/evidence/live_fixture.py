"""A small made-up live root for the cases about accounts and services."""
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
import tempfile

import evidence
from ferox_image import live_session
from ferox_image.documents import Diagnostic, parse_json
from ferox_image.units import Units

ROOT = "tests/evidence/fixtures/live-root.json"
POLICY = "tests/evidence/fixtures/live-session.json"
INPUTS = (ROOT, POLICY)
SYSTEM = "usr/lib/systemd/system"
USER = "usr/lib/systemd/user"


@contextmanager
def session(work: Path, edit: Callable[[dict, dict], object] = lambda files, links: None
            ) -> Iterator[tuple[live_session.Policy, Units]]:
    """Lay the root out, with one change, outside of the case's directory: absolute links must not be followed."""
    tree = parse_json((work / "live-root.json").read_bytes())
    edit(tree["files"], tree["links"])
    (work / "used-root.json").write_text(evidence.spell(tree), encoding="utf-8")
    policy = live_session.decode((work / "live-session.json").read_bytes())
    with tempfile.TemporaryDirectory(prefix="ferox-live-root-") as directory:
        lay_out(Path(directory), tree["files"], tree["links"])
        yield policy, live_session.units_of(policy, Path(directory))


def start_problems(policy: live_session.Policy, units: Units) -> list[dict]:
    """What the build says about the starts of the system's manager and of the live user's."""
    return found([*live_session.check_starts(policy.system, units),
                  *live_session.check_starts(policy.user, live_session.user_units_of(policy, units.root))])


def lay_out(root: Path, files: Mapping[str, str], links: Mapping[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for name, target in links.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)


def found(diagnostics: list[Diagnostic]) -> list[dict]:
    return [{"code": item.code, "at": item.path, "subject": item.subject, "related": item.related}
            for item in diagnostics]
