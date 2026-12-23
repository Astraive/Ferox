"""OSB-190: the approved packages in the order in which they can go into an empty root."""
import evidence
from ferox_image.lock import Package, decode
from ferox_image.native_root import check_order, plan

LOCK = "image/inputs.lock.json"
ticket = evidence.Ticket(
    "OSB-190", "Native extraction plan",
    limits=("The plan names an order. pacman installs all packages in one transaction, and every build compares its log with "
            "the plan: each package once, and none before one that it needs.",
            "The optional package is made up, because the image has no profile yet."))


def approved(work) -> tuple[list[Package], tuple[str, ...]]:
    lock = decode((work / "inputs.lock.json").read_bytes())
    return [package for package in lock.packages if package.target == "image"], lock.requested["image"]


@ticket.reference("Order the packages of the image's lock.", expected="Every required package is assigned one extraction step.",
                  require={"packages": 189, "steps": 189, "distinct": 189, "excluded": [], "early": []}, inputs=(LOCK,))
def locked_packages(work):
    packages, mandatory = approved(work)
    result = plan(packages, mandatory)
    names = [step["package"].rpartition("/")[2] for step in result["steps"]]
    needs = {package.name: package.requires for package in packages}
    return {
        "packages": len(packages), "steps": len(names), "distinct": len(set(names)), "excluded": result["excluded"],
        "early": [str(item) for item in check_order(result["steps"], needs, names)],
        "listed": sum(step["for"] == "the list of the profile" for step in result["steps"]), "needEachOther": sorted({
            tuple(sorted([step["package"], *step["together"]])) for step in result["steps"] if "together" in step
        }), "plan": {str(step["step"]): f"{step['package']} {step['version']}, for {step['for']}" for step in result["steps"]}
    }


@ticket.contrasting("Add a package that only an optional desktop profile would need, and one that it needs in turn.",
                    expected="Exclude it with its dependency reason.",
                    require={"steps": 189, "excluded": [
                        {"package": "image:extra/desktop-shell", "requiredBy": [], "reason": "no mandatory package needs it"},
                        {"package": "image:extra/desktop-toolkit", "requiredBy": ["image:extra/desktop-shell"],
                         "reason": "no mandatory package needs it"}]}, inputs=(LOCK,))
def optional_package(work):
    packages, mandatory = approved(work)
    extra = [
        Package("image", "extra", name, "1-1", "x86_64", name, f"{name}-1-1-x86_64.pkg.tar.zst", 1, "sha256:" + "0" * 64,
                ("MIT",), needs, "unreviewed")
        for name, needs in (("desktop-shell", ("desktop-toolkit",)), ("desktop-toolkit", ("glibc",)))
    ]
    result = plan([*packages, *extra], mandatory)
    return {"steps": len(result["steps"]), "excluded": result["excluded"]}


@ticket.contrasting("Install a small set in another order, one of them twice, and one that has no step.",
                    expected="The comparison with the log names each.",
                    require={"found": [["repeated-step", "glibc"], ["unplanned-package", "extra"], ["missed-step", "bash"],
                                       ["early-step", "readline"]]}, inputs=(LOCK,))
def other_order(work):
    steps = [{"package": f"image:core/{name}"} for name in ("glibc", "readline", "bash")]
    needs = {"glibc": (), "readline": ("glibc",), "bash": ("glibc", "readline")}
    return {"found": [[item.code, item.subject] for item in check_order(steps, needs, ["readline", "glibc", "glibc", "extra"])]}
