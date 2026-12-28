"""OSB-245: each stage of a build names the tools that worked in it, with the versions of that build."""
import json

import evidence
from ferox_image import build_stages

ticket = evidence.Ticket(
    "OSB-245", "Per-stage toolchain record",
    limits=("The real recipe, table of stages and pinned versions; the versions of the computer are made up. A build joins the table with what it "
            "measured, and writes it into its receipt.",
            "The programs that image/chroot-build.sh starts are found in its text. Those that mkarchiso and pacstrap start are in the table by "
            "review; no program was traced."))
RECIPE, TABLE, PINNED = "image/chroot-build.sh", "image/build-stages.json", "image/toolchain.json"
INPUTS = (RECIPE, TABLE, PINNED)


def given(work) -> tuple:
    pinned = json.loads((work / "toolchain.json").read_bytes())
    tools = {"host": {name: f"{name} of this computer" for name in pinned["host"]},
             "buildRoot": {tool["name"]: f"{tool['package']} {tool['version']}" for tool in pinned["tools"]}}
    locked = {"grep": "of the package list"}  # the one helper that image/toolchain.json does not pin by its files
    return build_stages.decode((work / "build-stages.json").read_bytes()), (work / "chroot-build.sh").read_text(encoding="utf-8"), tools, locked


@ticket.reference("Join the versions of the writer, the packer and the helpers with the stages of one build.",
                  expected="Every executed stage references the applicable toolchain identity.",
                  require={"stages": ["inputs", "prepare", "root", "payload", "medium", "result"], "withoutIdentity": [],
                           "writer": "libisoburn 1.5.8.2-1", "packer": "squashfs-tools 4.7.5-1"}, inputs=INPUTS)
def one_build(work):
    stages = build_stages.join(*given(work))
    recipe = (work / "chroot-build.sh").read_text(encoding="utf-8")
    return {"stages": list(stages), "withoutIdentity": [name for row in stages.values() for use in ("host", "buildRoot")
                                                        for name, identity in row[use].items() if not identity],
            "writer": stages["medium"]["buildRoot"]["xorriso"], "packer": stages["payload"]["buildRoot"]["mksquashfs"],
            "startedByTheRecipe": {name: build_stages.called(recipe, name) for name in ("prepare", "root", "payload", "medium")},
            "record": stages}


@ticket.contrasting("Leave the reader of the packed root out of what was measured. Then leave mtools out of the table, and let the recipe start a "
                    "program that nobody named.",
                    expected="Flag the incomplete build context.",
                    require={"notMeasured": [["incomplete-context", "/stages/payload", "bsdtar"]],
                             "notInTheTable": [["unnamed-helper", "/stages/payload", name] for name in ("mcopy", "mdir", "mmd")],
                             "newProgram": [["unnamed-helper", "/stages/medium", "implantisomd5"]]}, inputs=INPUTS)
def omitted_helper(work):
    def problems(edit) -> list[list]:
        table, recipe, tools, locked = given(work)
        table, recipe = edit(table, recipe, tools) or (table, recipe)
        return [[item["code"], item["path"], item["subject"]]
                for item in evidence.refusals(lambda: build_stages.join(table, recipe, tools, locked))]
    return {"notMeasured": problems(lambda table, recipe, tools: tools["buildRoot"].pop("bsdtar") and None),
            "notInTheTable": problems(lambda table, recipe, tools: table["stages"]["payload"]["buildRoot"].remove("mtools")),
            "newProgram": problems(lambda table, recipe, tools: (table, recipe.replace("medium() {\n    author\n", "medium() {\n    author\n    implantisomd5 out/a.iso\n")))}
