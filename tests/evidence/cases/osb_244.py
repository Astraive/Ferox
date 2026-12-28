"""OSB-244: a build names its recipe and its lock, and the two belong together."""
import json

import evidence
from ferox_image import candidate, workspace
from ferox_image.documents import canonical_bytes, sha256
from ferox_image.lock import decode
from small_build import FIXTURE

ticket = evidence.Ticket(
    "OSB-244", "Recipe-to-artifact lineage",
    limits=("A small repository with a recipe, a profile and a lock, and made-up receipts of the real form. The image workflow asks the same of "
            "each real image with scripts/image-contents.py review.",))


def recipe(work) -> tuple:
    """The lock and the parts of the recipe, as a build of the small repository computes them."""
    repository = work / "small-build/repository"
    lock = decode((repository / "image/inputs.lock.json").read_bytes())
    return lock, workspace.components(repository, lock)


def receipt(lock, parts) -> dict:
    return {"build": {"job": sha256(canonical_bytes(parts)), "components": parts}, "inputs": {"lock": {"identity": lock.identity}},
            "source": {"revision": "0" * 40}, "image": {"sha256": "a" * 64}}


def refused(lock, parts, value) -> list[list]:
    return [[item["code"], item["path"]] for item in evidence.refusals(lambda: candidate.lineage(value, lock, parts))]


@ticket.reference("Resolve the commit, the recipe and the lock that one build used.",
                  expected="The record identifies both the recipe and canonical lock.",
                  require={"problems": [], "lock": True, "recipe": True, "parts": ["builder", "lock", "profile", "recipe", "toolchain"]},
                  inputs=(FIXTURE,))
def one_build(work):
    lock, parts = recipe(work)
    found = candidate.lineage(receipt(lock, parts), lock, parts)
    return {"problems": refused(lock, parts, receipt(lock, parts)), "lock": found["lock"] == lock.identity,
            "recipe": found["recipe"] == parts["recipe"], "parts": sorted(parts), "lineage": found}


@ticket.contrasting("Pair the lock with the receipt of a build that had another recipe. Then write the right recipe into that receipt, and in a "
                    "last one let the inputs be admitted by another lock.",
                    expected="Reject the inconsistent build lineage.",
                    require={"otherRecipe": [["other-recipe", "/build/components/recipe"]],
                             "rewritten": [["other-lineage", "/build/job"]],
                             "otherLock": [["other-lineage", "/build/components/lock"]]}, inputs=(FIXTURE,))
def unrelated_receipt(work):
    lock, parts = recipe(work)
    path = work / "small-build/repository" / lock.recipe.operations[0].path
    path.write_text(path.read_text(encoding="utf-8") + "# another step\n", encoding="utf-8")
    other = receipt(*recipe(work))
    rewritten = json.loads(json.dumps(other))
    rewritten["build"]["components"] = parts
    admitted = receipt(lock, parts)
    admitted["inputs"]["lock"]["identity"] = "sha256:" + "1" * 64
    return {"otherRecipe": refused(lock, parts, other), "rewritten": refused(lock, parts, rewritten), "otherLock": refused(lock, parts, admitted)}
