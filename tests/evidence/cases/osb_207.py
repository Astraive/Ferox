"""OSB-207: the inventory of a tree is in the order of the bytes of its names."""
import os
import subprocess
import sys

import evidence
from ferox_image import inventory

ticket = evidence.Ticket(
    "OSB-207", "Path order vectors",
    limits=("Two locales of the C library that every system has, and two spellings of one letter. The file system has to keep "
            "names apart; workspace.probe checks that for the directory of a build.",))
FIXTURE = "tests/evidence/fixtures/live-home.json"  # any committed file: the names are made by the case
NAMES = ("Zebra", "apple", "Apple", "zebra", "\u00e9clair", "eclair", "\u00c9clair", "10", "9", "a-b", "a/b", "a.b", "\u4e2d")
TAKE = "import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; from ferox_image import inventory; " \
       "rows = inventory.take(Path(sys.argv[2])); " \
       "sys.stdout.buffer.write(inventory.encode({name: {'type': row['type']} for name, row in rows.items()}))"


def fill(directory, names) -> None:
    for name in names:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")


@ticket.reference("List mixed-case and non-ASCII names in programs with the locales C and C.UTF-8, made in opposite order.",
                  expected="Both ordered inventories agree byte for byte.",
                  require={"equal": True, "order": [".", "10", "9", "Apple", "Zebra", "a", "a-b", "a.b", "a/b", "apple",
                                                    "eclair", "zebra", "\u00c9clair", "\u00e9clair", "\u4e2d"]}, inputs=(FIXTURE,))
def two_locales(work):
    results = []
    for number, (locale, names) in enumerate((("C", NAMES), ("C.UTF-8", NAMES[::-1]))):
        fill(work / f"tree-{number}", names)
        results.append(subprocess.run([sys.executable, "-I", "-B", "-c", TAKE, evidence.ROOT / "image", work / f"tree-{number}"],
                                      env={"LC_ALL": locale}, check=True, capture_output=True).stdout)
    return {"equal": results[0] == results[1], "order": list(evidence.parse_json(results[0]))}


@ticket.contrasting("Add a name that differs only in how one letter is composed, one that differs only in case, and one that "
                    "is no UTF-8.",
                    expected="Keep both distinct.",
                    require={"rows": 5, "digests": 4, "lookAlikes": [["Cafe\u0301", "Caf\u00e9", "caf\u00e9"]]}, inputs=(FIXTURE,))
def look_alikes(work):
    tree = work / "tree"
    tree.mkdir()
    names = ("Caf\u00e9", "Cafe\u0301", "caf\u00e9", os.fsdecode(b"bad\xff"))
    for number, name in enumerate(names):
        (tree / name).write_text(str(number))
    rows = inventory.take(tree)
    (tree / names[3]).unlink()  # the record cannot name it
    found = [list(group) for group in inventory.look_alikes(rows)]
    return {"rows": len(rows), "digests": len({row["digest"] for row in rows.values() if "digest" in row}),
            "lookAlikes": found, "notUtf8": "bad\\udcff" in inventory.encode(rows).decode("ascii")}
