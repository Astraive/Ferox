"""BLD-015: a difference between two builds is put into its layer, and stays a difference."""
import time

import evidence
from ferox_image import contents
from small_medium import FIXTURE, describe

ticket = evidence.Ticket(
    "BLD-015", "Difference report taxonomy",
    limits=("Small media with made-up receipts. The image workflow compares two whole builds from separate computers with "
            "the same code.",))


def receipt(description: dict, number: int, **build) -> dict:
    return {"build": {"id": f"build-{number}", "root": f"root-{number}", "resumed": False, "components": {}, **build},
            "source": {"revision": "0" * 40}, "image": {"sha256": description["image"]["digest"].partition(":")[2]},
            "inputs": {"lock": {"identity": "sha256:" + "1" * 64}, "objects": {"fromStore": 0}}, "tools": {"buildRoot": {}, "host": {}}, "sourceDateEpoch": 0}


def compared(work, **second) -> dict:
    sides = [describe(work)]
    time.sleep(1.1)  # so that a clock in the medium would show
    sides.append(describe(work, **second))
    return contents.compare(*sides, tuple(receipt(side, number) for number, side in enumerate(sides)))


def short(report: dict) -> dict:
    return {"status": report["status"], "identicalBytes": report["identicalBytes"], "firstLayer": report["firstLayer"],
            "layers": {name: [row["path"] for row in rows] for name, rows in report["layers"].items()}}


@ticket.reference("Compare two media that were made from the same files.",
                  expected="Identical bytes are reported from the digests, with no difference in any layer.",
                  require={"status": "reproduced", "identicalBytes": True, "firstLayer": None}, inputs=(FIXTURE,))
def same_files(work):
    return short(compared(work))


@ticket.contrasting("Change only the label of the medium, and in another pair only one file of the root.",
                    expected="Different report categories, both unresolved.",
                    require={"metadata": {"status": "unresolved", "identicalBytes": False, "firstLayer": "media-metadata",
                                          "layers": {"input-set": [], "root-entry": [], "loader-asset": [], "media-metadata": ["label"],
                                                     "output-bytes": ["small.iso"]}},
                             "payloadFirstLayer": "root-entry", "payloadPaths": ["etc/hostname"], "payloadStatus": "unresolved"},
                    inputs=(FIXTURE,))
def label_and_content(work):
    metadata = short(compared(work, volume="OTHER"))
    payload = compared(work, change_root=lambda tree: (tree / "etc/hostname").write_text("other\n"))
    return {"metadata": metadata, "payloadFirstLayer": payload["firstLayer"], "payloadStatus": payload["status"],
            "payloadPaths": [row["path"] for row in payload["layers"]["root-entry"]], "payload": short(payload)["layers"],
            "gate": payload["gate"]}


@ticket.contrasting("Offer one build twice, and a build that went on after a stop.",
                    expected="Neither is a second clean build, also when the bytes are equal.",
                    require={"sameBuild": ["same-build"], "resumed": ["resumed-build"]}, inputs=(FIXTURE,))
def no_second_build(work):
    side = describe(work)

    def codes(*receipts):
        return [item["code"] for item in evidence.refusals(lambda: contents.compare(side, side, receipts))]
    return {"sameBuild": codes(receipt(side, 1), receipt(side, 1)), "resumed": codes(receipt(side, 1), receipt(side, 2, resumed=True))}
