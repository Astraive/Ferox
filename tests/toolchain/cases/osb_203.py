"""OSB-203: generated times come from the snapshot's date, not from a clock."""
import json
import subprocess

import evidence
from ferox_image import contents, environment, staging
from ferox_image.documents import parse_json
from small_medium import EPOCH, FIXTURE, SESSION, checkout, owners, pack, unpack

ticket = evidence.Ticket(
    "OSB-203", "Timestamp origin sample",
    limits=("Two clocks, both later than the snapshot. A clock that is behind it is refused before a build starts, because "
            "mksquashfs replaces only later times.",))
INPUTS = "image/inputs.json"
GENERATE = "import os,sys,time; open(sys.argv[1],'w').write('made during the build'); os.utime(sys.argv[1],(time.time(),)*2)"


@ticket.reference("Make a file and pack a root under two guest clocks that are four years apart.",
                  expected="Generated file times are identical and traceable.",
                  require={"clocksSeen": [1_800_000_000, 1_930_000_000], "samePackedBytes": True, "packedAt": EPOCH,
                           "times": [EPOCH], "sourceOfTheRealBuild": ["2026-12-15", "1797292800"]}, inputs=(FIXTURE, SESSION, INPUTS))
def two_clocks(work):
    shim = work / "clock.so"
    subprocess.run(["gcc", "-shared", "-fPIC", "-O1", "-o", shim, work / "small-medium/clock.c"], check=True)
    seen, digests, rows = [], [], None
    for number, clock in enumerate((1_800_000_000, 1_930_000_000)):
        changed = {"LD_PRELOAD": str(shim), "FEROX_TEST_CLOCK": str(clock)}
        root = work / f"root-{number}"
        staging.place(checkout(work, f"checkout-{number}", when=clock), root, owners(work).numbers("root:root"), EPOCH)
        subprocess.run(["python3", "-I", "-c", GENERATE, root / "generated"], check=True, env=changed)
        seen.append(int((root / "generated").stat().st_mtime))
        digests.append(pack(root, work / "packed", **changed))
        rows = unpack(work / "packed", work / "unpacked")
        made = contents.packed_root(work / "packed", {"start": 0, "bytes": (work / "packed").stat().st_size})["made"]
        (work / "packed").unlink()
    shim.unlink()
    inputs = parse_json((work / "inputs.json").read_bytes())
    return {"clocksSeen": seen, "samePackedBytes": digests[0] == digests[1], "packedAt": made,
            "times": sorted({row["time"] for row in rows.values() if row["type"] != "directory" or row["time"] != EPOCH}),
            "sourceOfTheRealBuild": [inputs["snapshot"]["date"], environment.source_date_epoch(inputs)]}


@ticket.contrasting("Remove the snapshot's date, and start a stage without a time.",
                    expected="Stop rather than falling back to the builder clock.",
                    require={"withoutDate": [["missing-time-source", "SOURCE_DATE_EPOCH"]], "emptyDate": [["missing-time-source", "SOURCE_DATE_EPOCH"]],
                             "stageWithoutTime": [["missing-setting", "SOURCE_DATE_EPOCH"]]},
                    inputs=(INPUTS, "image/build-environment.json"))
def no_time_source(work):
    inputs = json.loads((work / "inputs.json").read_bytes())
    stage = environment.decode((work / "build-environment.json").read_bytes())["stage"]

    def codes(action):
        return [[item["code"], item["subject"]] for item in evidence.refusals(action)]
    del inputs["snapshot"]["date"]
    result = {"withoutDate": codes(lambda: environment.source_date_epoch(inputs))}
    inputs["snapshot"]["date"] = ""
    return result | {"emptyDate": codes(lambda: environment.source_date_epoch(inputs)),
                     "stageWithoutTime": codes(lambda: environment.effective(stage, {"SOURCE_DATE_EPOCH": "1"}, {}))}
