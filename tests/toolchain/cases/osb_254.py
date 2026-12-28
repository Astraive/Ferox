"""OSB-254: a difference that only the medium has is traced to its descriptor, its bytes and its writer."""
import evidence
from two_jobs import INPUTS, LIMIT, Job, compared

ticket = evidence.Ticket("OSB-254", "Media region comparison", limits=(
    LIMIT, "The medium is cut at its own boundaries: tables, descriptors, files and partition. The directories and path tables between them are "
    "one region."))
PUBLISHER = 16 * 2048 + 318


@ticket.reference("Write two media from the same root and loaders with other labels, and compare them region by region.",
                  expected="Separate filesystem and catalog metadata from payload bytes.",
                  require={"payloadRegionsThatDiffer": [], "kinds": ["metadata"], "whole": True, "firstLayer": "media-metadata"}, inputs=INPUTS)
def equal_payload(work):
    jobs = Job(work, "one"), Job(work, "two")
    jobs[0].build()
    jobs[1].build(volume="OTHER")
    report, regions = compared(*jobs), jobs[0].contents["regions"]
    ends = [0, *(row["start"] + row["bytes"] for row in regions)]
    return {"payloadRegionsThatDiffer": [row["name"] for row in report["regions"] if row["kind"] == "payload"],
            "kinds": sorted({row["kind"] for row in report["regions"]}), "firstLayer": report["firstLayer"],
            "whole": [row["start"] for row in regions] == ends[:-1] and ends[-1] == jobs[0].contents["image"]["bytes"],
            "differ": [row["name"] for row in report["regions"]],
            "regions": [[row["name"], row["kind"], row["writer"], row["start"], row["bytes"]] for row in regions]}


@ticket.contrasting("Change one byte of the primary volume descriptor in the second medium.",
                    expected="Report its corresponding byte region and responsible writer.",
                    require={"regions": [{"name": "primary volume descriptor", "kind": "metadata", "writer": "xorriso", "change": "bytes",
                                          "places": [[32768, 34816], [32768, 34816]]}], "changedByteInside": True, "rootEqual": True,
                             "verdict": "nondeterministic"}, inputs=INPUTS)
def one_descriptor(work):
    def patch(iso):
        with iso.open("r+b") as stream:
            stream.seek(PUBLISHER)
            stream.write(b"X")
    jobs = Job(work, "one"), Job(work, "two")
    jobs[0].build()
    jobs[1].build(keep=patch)
    report = compared(*jobs)
    (start, end), _ = report["regions"][0]["places"]
    return {"regions": [{key: value for key, value in row.items() if key != "digests"} for row in report["regions"]],
            "changedByteInside": start <= PUBLISHER < end, "rootEqual": report["root"]["equal"], "verdict": report["verdict"]}
