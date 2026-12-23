#!/usr/bin/env python3
"""Compare the unpacked root of a Ferox live image with the reviewed session, services, packages and files.

    sudo unsquashfs -d root ISO/ferox/x86_64/airootfs.sfs
    sudo python3 -B scripts/check-live-root.py root [--iso ISO --out DIR]

Needs root, because some directories of the image are private. It changes nothing in the root. With --iso it also logs the
live user in to the root, under a layer in memory, once as it is and once without a command it should have. DIR receives
services.json, a table of enabled, on-demand and installed units for each service manager, and receipts tied to the ISO.
"""
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
import argparse
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "image"), str(ROOT / "tests/boot")]

from boot_test import repository_state  # noqa: E402
from ferox_image import (contents, first_start, integration, inventory, live_session, live_terminal, lock as input_lock,  # noqa: E402
                         roles, root_files)  # noqa: E402
from ferox_image.documents import Refusal, parse_json  # noqa: E402
from guest_cases import evidence_pointer  # noqa: E402
from serial_vm import sha256  # noqa: E402

PROCEDURE = ("scripts/check-live-root.py", "image/ferox_image/live_session.py", "image/ferox_image/root_files.py",
             "image/ferox_image/live_state.py", "image/ferox_image/live_terminal.py", "image/ferox_image/units.py",
             "image/ferox_image/account_residue.py", "image/ferox_image/closure.py", "image/ferox_image/first_start.py",
             "image/ferox_image/native_root.py", "image/ferox_image/root_ledger.py",
             "image/ferox_image/roles.py", "image/input-roles.json", "image/early-boot.json",
             "image/live-session.json", "image/live-state.json", "image/live-terminal.json", "image/media-layout.json",
             "image/root-files.json")
WITHOUT = "usr/bin/less"  # a command of image/live-terminal.json that nothing at the login needs


def procedure_revision() -> str:
    return hashlib.sha256(b"".join((ROOT / name).read_bytes() for name in PROCEDURE)).hexdigest()


def receipt(iso: Path, criterion: str, target: str, result: str, problems: list[str], limits: tuple[str, ...]) -> dict:
    revision, dirty = repository_state()
    observation = {
        "capturedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "verdict": "Fail" if problems else "Pass",
        "evidencePointer": evidence_pointer(), "result": result,
        "limitations": [*limits, *(["The checkout had local changes on top of the source revision."] if dirty else [])]}
    if problems:
        observation["rationale"] = "; ".join(problems[:20])
    return {
        "schemaVersion": "1.0", "criterionId": criterion, "source": {"revision": revision},
        "subject": {"kind": "image", "identity": iso.name, "sha256": sha256(iso)},
        "target": {"id": "live-root-files", "modality": "synthetic", "configuration": target},
        "procedure": {"id": PROCEDURE[0], "revision": procedure_revision()}, "observation": observation}


def try_start(iso: Path, root: Path, policy: live_session.Policy) -> dict[str, dict]:
    """Both cases of OSB-201: the root as it is becomes ready, and without one command it does not."""
    terminal = live_terminal.decode((ROOT / "image/live-terminal.json").read_bytes())
    user, frozen = policy.live_user.name, inventory.identity(inventory.take(root))
    target = (f"The image's root {frozen}, under an overlay in memory, in its own mount, process and network namespaces "
              "with the kernel of the build machine")
    limits = ("The kernel and the services of the image did not run, so this is no boot. The virtual machine tests are.",
              "The build does the same with the staged root before it is packed; its inventory is the same as this one's.")
    results = {}
    for name, without in (("staged-root", ""), ("missing-command", WITHOUT)):
        try:
            said = first_start.judge(first_start.run(root, user, terminal.commands, without), user, terminal.commands)
            text, refused = f"{user} reached {said['shell']} without a desktop, and {len(said['commands'])} commands started", []
        except Refusal as refusal:
            text, refused = f"Not ready: {refusal}", [(item.code, item.subject) for item in refusal.diagnostics]
        wanted = [("missing-command", Path(without).name)] if without else []
        problems = [] if refused == wanted else [f"expected {wanted or 'a ready root'}, found {refused or 'a ready root'}"]
        before = f"With /{without} taken away in the overlay. " if without else ""
        unchanged = inventory.identity(inventory.take(root)) == frozen
        problems += [] if unchanged else ["the root changed"]
        results[f"first-start-{name}-receipt"] = receipt(
            iso, f"OSB-201/{name}", target, f"{before}{text}. The root itself is unchanged: "
            f"{str(unchanged).lower()}.", problems, limits)
    return results


def split(iso: Path, root: Path, policy: live_session.Policy, ledger: dict) -> tuple[dict[str, dict], dict]:
    """Both cases of BRG-001 on the packages of the image, and the document from which a reviewer can repeat them."""
    lock = input_lock.decode((ROOT / "image/inputs.lock.json").read_bytes())
    rows = inventory.take(root)
    facts = roles.of_root(ROOT / "image", root, rows, ledger["programs"]["needs"], lock, policy)
    # The hook is one more file of the root and one more name in HOOKS. image/early-boot.json does not know it.
    with_hook = roles.early(rows | {roles.HOOK: {"type": "file"}}, parse_json((ROOT / "image/early-boot.json").read_bytes())["contents"],
                            [*roles.boot_hooks(root), Path(roles.HOOK).name])
    without, control, negative = (roles.report(**one) for one in (
        facts, roles.with_payload(facts), roles.with_payload(facts, with_hook)))
    installed = root_files.installed_packages(root)
    listed = integration.native_inventory("\n".join(f"{name} {version}" for name, version in installed.items()))
    same = without[0]["boot"] == control[0]["boot"]
    refused = [[item.code, item.path, *item.related] for item in negative[1]]
    wanted = [["boot-needs-optional", f"/{roles.HOOK}", "/usr/bin/scud-sh"]]
    target = f"The image's root, unpacked and read on the build machine; native inventory {listed['identity']}"
    limits = ("The packages of Scud and Glint, and the hook, were made up. No image has any.",
              "Files that a program opens by itself, such as plugins, are not followed. Their packages come in through the "
              "packages' own dependencies.")
    boot = without[0]["boot"]
    receipts = {
        "input-split-receipt": receipt(
            iso, "BRG-001/with-and-without", target, f"The start needs {len(boot['packages'])} of {len(facts['packages'])} packages, "
            f"{boot['identity']}, with the optional packages beside them and without. Optional inputs in the image: "
            f"{len(without[0]['optional'])}; edges of the start to one: {len(without[1]) + len(control[1])}.",
            ([] if same else ["the two boot closures differ"]) + [str(item) for item in (*without[1], *control[1])], limits),
        "input-split-hook-receipt": receipt(
            iso, "BRG-001/hook-of-scud", target, f"With one more boot hook in HOOKS, whose interpreter only the optional package has: {refused}. "
            "scripts/image-root.py stops a build at such a finding, before the root is packed.",
            [] if refused == wanted else [f"expected {wanted}"], limits)}
    identity = {"image": f"sha256:{sha256(iso)}", "revision": repository_state()[0], "target": "live-root-files"}
    return receipts, integration.comparison(
        "BRG-001", identity, {"notApplicable": "Nothing was started."}, listed,
        {"control": {"withoutPayload": without[0], "withPayload": control[0]["boot"], "same": same},
         "negative": {"hook": f"/{roles.HOOK}", "refused": refused, "boot": negative[0]["boot"]}},
        {"notApplicable": "Nothing was started, so nothing was called."})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    parser.add_argument("--iso", type=Path)
    parser.add_argument("--out", type=Path, metavar="DIR")
    args = parser.parse_args()
    if bool(args.iso) != bool(args.out):
        parser.error("--iso and --out belong together")
    policy = live_session.decode((ROOT / "image/live-session.json").read_bytes())
    layout = contents.read_layout((ROOT / "image/media-layout.json").read_bytes())
    ledger, found = root_files.review(ROOT / "image", args.root, lost=layout["root"]["notKept"])
    problems = list(map(str, found))
    table = {"system": live_session.service_states(policy.system, live_session.units_of(policy, args.root)),
             "user": live_session.service_states(policy.user, live_session.user_units_of(policy, args.root))}
    summary = f"{len(root_files.installed_packages(args.root))} packages, {len(root_files.files(args.root))} files"
    for manager, rows in table.items():
        states = Counter(row["state"] for row in rows.values())
        summary += f"; {manager} units: " + ", ".join(f"{count} {state}" for state, count in sorted(states.items()))
    summary += (
        f"; {len(ledger['paths'])} paths with an owner, {len(ledger['links'])} links, {len(ledger['programs']['needs'])} programs and "
        f"libraries, {len(ledger['owners'])} owners, {sum(ledger['accounts'].values())} records of accounts")
    print(summary)
    for problem in problems:
        print(f"ERROR: {problem}", file=sys.stderr)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        receipts = {"receipt": receipt(
            args.iso, "IMG-003/reviewed-root", "The image's root file system, unpacked and read on the build machine",
            f"{summary}. Differences from the reviewed accounts, home, services, writable places, shell, commands, consoles, "
            f"packages, files, links, owners, attributes and libraries: {len(problems)}.", problems,
            ("The files were read, and nothing was started. The receipts of the virtual machine tests cover the start.",)),
            **try_start(args.iso, args.root, policy)}
        made, comparison = split(args.iso, args.root, policy, ledger)
        receipts |= made
        (args.out / "base-input-split-comparison.json").write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
        print("COMPARISON " + json.dumps({"name": "base-input-split", "value": comparison}))
        for name, value in ({"services": table} | receipts).items():
            (args.out / f"{name}.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
            print(f"{'SERVICES' if value is table else 'RECEIPT'} {json.dumps(value)}")  # for the job's log
        problems += [name for name, value in receipts.items() if value["observation"]["verdict"] != "Pass" and name != "receipt"]
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
