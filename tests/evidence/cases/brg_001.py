"""BRG-001: what each input is for, and that the start needs none of the optional ones."""
import evidence
from ferox_image import closure, roles
from ferox_image.lock import Package
from root_fixture import INPUTS, LIMIT, Lab

ROLES = "image/input-roles.json"
ticket = evidence.Ticket(
    "BRG-001", "Base input split comparison", limits=(
        LIMIT, "This is about files, before an image exists. So there is no image digest, no boot generation and no provider call; "
        "the receipts BRG-001 of scripts/check-live-root.py have the image and its real packages, and those of BRG-002 count calls."))
HOOK = "etc/initcpio/hooks/small"
ENTRIES = {"usr/bin/bash": "the shell of the login", "usr/bin/check-disk": "systemd starts check-disk.service"}
OPTIONAL = {
    "scud": {"version": "1-1", "requires": ["glibc"], "files": {
        "usr/bin/scud": {"program": ["libc.so.6"]}, "usr/bin/scud-sh": {"program": ["libc.so.6"]}}},
    "glint": {"version": "1-1", "requires": ["scud"], "files": {"usr/bin/glint": {"program": ["libc.so.6"]}}}}


def split(work, payload: bool, hook: str = "", shell_needs: str = "") -> dict:
    def edit(data):
        data["packages"] |= OPTIONAL if payload else {}
        if hook:
            data["profile"][HOOK] = {"text": f"#!{hook}\n", "mode": "0755"}
        if shell_needs:
            data["packages"]["bash"]["requires"].append(shell_needs)
    lab = Lab(work, edit)
    packages = [
        Package("image", "core", name, package["version"], "x86_64", name, name, 1, f"sha256:{number:064x}", ("MIT",),
                tuple(package["requires"]), "unreviewed") for number, (name, package) in enumerate(lab.packages.items(), 1)]
    needs, unresolved = lab.on_disk(lambda root: closure.check(root, lab.rows, {}))
    entries = ENTRIES | ({HOOK: "the initramfs hook small"} if hook else {})
    result, found = roles.report(packages, lab.contributed, needs["needs"], entries, roles.decode((work / "input-roles.json").read_bytes()))
    return result | {"found": [{"code": item.code, "at": item.path, "needs": list(item.related), "of": item.subject}
                               for item in (*found, *unresolved)]}


@ticket.reference(
    "Follow the start of the small root twice: with packages of Scud and Glint beside the native ones, and without them.",
    expected="The two boot closures have identical native identities, and neither consumes an optional payload.", require={
        "same": True, "found": [[], []], "optional": [["image:core/glint", "image:core/scud"], []],
        "boot": ["bash", "diskio", "disktools", "filesystem", "glibc"],
        "roles": {"image:core/bash": "boot-critical native artifact", "image:core/diskio": "boot-critical native artifact",
                  "image:core/disktools": "boot-critical native artifact", "image:core/filesystem": "boot-critical native artifact",
                  "image:core/glibc": "boot-critical native artifact", "image:core/glint": "optional Glint integration",
                  "image:core/scud": "optional Scud integration"}
    }, inputs=(*INPUTS, ROLES))
def with_and_without(work):
    both = [split(work, payload) for payload in (True, False)]
    return {"same": both[0]["boot"] == both[1]["boot"], "found": [one["found"] for one in both],
            "optional": [one["optional"] for one in both],
            "boot": sorted(row.split()[0].rpartition("/")[2] for row in both[0]["boot"]["packages"]),
            "identity": both[0]["boot"]["identity"], "roles": {name: row["role"] for name, row in both[0]["inputs"].items()},
            "consumers": {name: row["consumer"] for name, row in both[0]["inputs"].items()}}


@ticket.contrasting(
    "Add a hook of the initramfs whose interpreter is only in Scud's package. Then let the shell's package need Scud.",
    expected="Name the hook and the interpreter, and refuse the root before it is packed.", require={
        "hook": [{"code": "boot-needs-optional", "at": f"/{HOOK}", "needs": ["/usr/bin/scud-sh"], "of": "image:core/scud"}],
        "package": [{"code": "boot-needs-optional", "at": "/packages/bash", "needs": ["scud"], "of": "image:core/scud"}],
        "scud": "optional Scud integration",
        "withoutThePayload": [{"code": "unresolved-need", "at": f"/{HOOK}", "needs": ["/usr/bin/scud-sh", f"/{HOOK}"], "of": HOOK}]
    }, inputs=(*INPUTS, ROLES))
def hook_of_scud(work):
    refused = split(work, True, hook="/usr/bin/scud-sh")
    return {"hook": refused["found"], "scud": refused["inputs"]["image:core/scud"]["role"],
            "package": split(work, True, shell_needs="scud")["found"],
            "withoutThePayload": split(work, False, hook="/usr/bin/scud-sh")["found"]}
