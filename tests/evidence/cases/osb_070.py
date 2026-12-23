"""OSB-070: a changed recipe, lock or toolchain makes another job."""
import evidence
from small_build import FIXTURE, Lab

ticket = evidence.Ticket("OSB-070", "Resume invalidation matrix",
                         limits=("Miniature builds with the job code of scripts/build-iso.sh, stopped after the prepare stage.",))


def stopped_and_changed(work, change) -> dict:
    with Lab(work) as lab:
        lab.run("image", "--resume", "--stop", "after-prepare")
        change(lab)
        trace = lab.run("image", "--resume")["trace"]
        run = [line[6:] for line in trace if line.startswith("stage ")]
        return {"reused": [name for name in ("inputs", "prepare", "build") if name not in run], "trace": trace,
                "resumed": lab.receipt("image")["resumed"]}


@ticket.reference("Go on with matching toolchain, lock and recipe.",
                  expected="Record which stage was reused.",
                  require={"reused": ["inputs", "prepare"], "resumed": True}, inputs=(FIXTURE,))
def nothing_changed(work):
    return stopped_and_changed(work, lambda lab: None)


@ticket.contrasting("Change one part at a time. For the recipe, only the order of its two operations.",
                    expected="Require a fresh job with no intermediate inheritance.",
                    require={"reused": {name: [] for name in ("recipeOrder", "recipeFile", "toolchain", "lock", "profile", "builder")}},
                    inputs=(FIXTURE,))
def one_part_changed(work):
    changes = {
        "recipeOrder": lambda lab: lab.change_lock(lambda lock: lock["recipe"]["operations"].reverse()),
        "recipeFile": lambda lab: lab.change("image/assemble.sh", lambda text: text + "# Changed.\n"),
        "toolchain": lambda lab: lab.change("image/toolchain.json", lambda text: text.replace("1-1", "1-2")),
        "lock": lambda lab: lab.change_lock(lambda lock: lock["packages"][-1].update(digest="sha256:" + "9" * 64)),
        "profile": lambda lab: lab.change("image/profile/motd", lambda text: text + "Changed.\n"),
        "builder": lambda lab: lab.change("scripts/build.sh", lambda text: text + "# Changed.\n")}
    results = {name: stopped_and_changed(work, change) for name, change in changes.items()}
    return {"reused": {name: result["reused"] for name, result in results.items()},
            "resumed": {name: result["resumed"] for name, result in results.items()}}
