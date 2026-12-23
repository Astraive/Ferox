"""OSB-066: a build knows how much space it needs before it writes."""
from pathlib import Path

import evidence
from small_build import FIXTURE, Lab
from ferox_image import workspace
from ferox_image.lock import decode

ticket = evidence.Ticket(
    "OSB-066", "Workspace capacity worksheet",
    limits=("An estimate from the packed sizes in the lock, with factors that were measured once and rounded up. The image "
            "workflow prints what a whole build really used.",))
LOCK = "image/inputs.lock.json"


@ticket.reference("Estimate the space for the image of the committed lock.",
                  expected="Report both working and retained storage estimates.",
                  require={"areas": ["retained", "working"], "packedRootSmallerThanUnpacked": True, "enoughSpace": []},
                  inputs=(LOCK,))
def known_root(work):
    sheet = workspace.worksheet(decode((work / "inputs.lock.json").read_bytes()))
    ample = evidence.refusals(lambda: workspace.check_capacity(sheet, Path("/work"), Path("/output"),
                                                               lambda path: (1, 100 << 30)))
    return {"areas": sorted(sheet), "enoughSpace": ample,
            "packedRootSmallerThanUnpacked": sheet["working"]["packed root"] < sheet["working"]["root of the image"],
            "MiB": {area: {name: size >> 20 for name, size in rows.items()} for area, rows in sheet.items()}}


@ticket.contrasting("Offer 2 GiB for the work, and in a second try too little on a separate disk for the result.",
                    expected="Return an actionable capacity result without an incomplete candidate.",
                    require={"oneDisk": ["/work"], "resultDisk": ["/output"], "namesTheNeed": True, "written": []},
                    inputs=(LOCK, FIXTURE))
def too_little(work):
    sheet = workspace.worksheet(decode((work / "inputs.lock.json").read_bytes()))
    with Lab(work) as lab:
        messages, refused = [], {}
        for name, free in (("oneDisk", {"work": (1, 2 << 30), "image": (1, 2 << 30)}),
                           ("resultDisk", {"work": (1, 100 << 30), "image": (2, 100 << 20)})):
            def attempt(free=free):
                try:
                    workspace.check_capacity(sheet, lab.work, lab.root / "image", lambda path: free[path.name])
                except workspace.Refusal as refusal:
                    messages.append(str(refusal).replace(str(lab.root), ""))
                    raise
            refused[name] = [item["path"] for item in evidence.refusals(attempt)]
        return {**refused, "messages": messages, "namesTheNeed": all("needs" in text and "free some" in text for text in messages),
                "written": [str(path) for path in lab.work.iterdir()] + lab.places()}
