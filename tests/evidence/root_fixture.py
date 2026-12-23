"""A small made-up root of five packages, a profile and three steps of a build, for the cases about the root's ledger."""
from collections.abc import Callable
from pathlib import Path
import gzip
import tempfile

import evidence
from early_fixture import program
from ferox_image import native_root, root_files, root_ledger
from ferox_image.documents import canonical_bytes, parse_json, sha256

ROOT = "tests/evidence/fixtures/small-root.json"
INPUTS = (ROOT,)
LIMIT = ("The packages and files are made up. Every build does the same with the real root before it packs it, and stops on "
         "the same findings.")
MADE, EPOCH = 1000, 2000


class Lab:
    """The fixture, after one change. The changed one is saved beside the inputs, so that its digest is recorded."""

    def __init__(self, work: Path, edit: Callable[[dict], object] = lambda data: None):
        self.data = parse_json((work / "small-root.json").read_bytes())
        edit(self.data)
        (work / "used-root.json").write_text(evidence.spell(self.data), encoding="utf-8")
        self.packages, self.reviewed = self.data["packages"], root_files.decode(canonical_bytes(self.data["reviewed"]))

    @staticmethod
    def content(entry: dict) -> bytes:
        for kind in ("program", "library"):
            if kind in entry:
                return program(entry[kind], library=kind == "library")
        return entry["text"].encode()

    def row(self, name: str, entry: dict, time: int) -> dict:
        kind = "directory" if name.endswith("/") or name == "." else "link" if "link" in entry else "file"
        mode = entry.get("mode", "0755" if kind == "directory" or "program" in entry else "0777" if kind == "link" else "0644")
        row = {
            "type": kind, "mode": mode, "owner": entry.get("owner", 0), "group": entry.get("group", 0),
            "time": entry.get("time", time)
        }
        return row | ({"target": entry["link"]}
                      if kind == "link" else {"digest": sha256(self.content(entry))} if kind == "file" else {})

    def record(self, package: str) -> bytes:
        """The package's list of files, as pacman writes it."""
        lines = ["#mtree"]
        for name, entry in self.packages[package]["files"].items():
            row = self.row(name, entry, MADE)
            extra = {"link": f" link={row.get('target')}", "file": f" sha256digest={row.get('digest', '')[7:]}",
                     "directory": ""}[row["type"]]
            lines.append(
                f"./{name.rstrip('/')} time={row['time']}.0 mode={row['mode'][1:]} uid={row['owner']} gid={row['group']} "
                f"type={ {'directory': 'dir'}.get(row['type'], row['type'])}{extra}")
        return gzip.compress("\n".join(lines).encode(), mtime=0)

    @property
    def contributed(self) -> native_root.Contributions:
        return native_root.contributions({name: self.record(name) for name in self.packages})

    @property
    def rows(self) -> dict[str, dict]:
        """The finished root: packages, then what the build made, then the profile."""
        rows = {}
        for entries, time in (*((package["files"], MADE) for package in self.packages.values()), (self.data["generated"], EPOCH),
                              (self.data["profile"], EPOCH)):
            for name, entry in entries.items():
                rows.setdefault(name.rstrip("/"), {})
                rows[name.rstrip("/")] = self.row(name, entry, time)
        return dict(sorted(rows.items()))

    @property
    def profile(self) -> list[str]:
        return [name.rstrip("/") for name in self.data["profile"]]

    def account(self) -> tuple[dict, list]:
        return root_ledger.account(self.rows, self.contributed, self.profile, self.reviewed)

    def on_disk(self, action: Callable[[Path], object]) -> object:
        """Lay the files out in a directory outside of the record, for what has to read them."""
        entries = {name: entry for package in self.packages.values() for name, entry in package["files"].items()}
        with tempfile.TemporaryDirectory(prefix="ferox-small-root-") as directory:
            root = Path(directory)
            for name, entry in {**entries, **self.data["generated"], **self.data["profile"]}.items():
                path = root / name
                if name.endswith("/") or name == ".":
                    path.mkdir(parents=True, exist_ok=True)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                if "link" in entry:
                    path.symlink_to(entry["link"])
                else:
                    path.write_bytes(self.content(entry))
            return action(root)


def found(diagnostics) -> list[dict]:
    return [{"code": item.code, "at": item.path, "related": list(item.related)} for item in diagnostics]
