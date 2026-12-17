# Operator capability without a desktop

**OSB-003 | Operator capability scorecard | Paper only**

This study for [Ferox #12](https://github.com/Astraive/Ferox/issues/12)
compares an Arch-derived base with Debian as an alternative. It proposes
inspection routes, not support. No guest was built, booted, logged into, or
inspected. The results describe what the pinned inputs and command contracts
allow on paper; execution is **Not run**.

## Inputs and evidence boundary

Compare the same minimal x86-64 guest shape for both bases: an already
available local text terminal and account, a populated native package database,
Bash, a running local systemd system manager and journald unit, the util-linux
inspection tools, and readable guest sysfs and proc mount metadata. These are
conditions of the paper comparison, not a claim that an existing image ships
them or that a local login has been verified. A command must inspect the
identified guest root, system manager or mount namespace, never the build
host, the paired guest, or an isolated foreign package root.

| Base | Pinned input record | Native ownership authority |
| --- | --- | --- |
| Arch-derived x86_64 | [Arch archive, 2026-12-15](https://archive.archlinux.org/repos/2026/12/15/), dated `core` and `extra`. The [OSB-001 fixture at merged #265](https://github.com/Astraive/Ferox/blob/94cde6abe0f78b7bd5d88ec68f4a76a0e8efe729/docs/architecture/base-candidates/examples/osb-001.json) pins the snapshot; its [FND-001 input record](https://github.com/Astraive/Ferox/blob/94cde6abe0f78b7bd5d88ec68f4a76a0e8efe729/docs/architecture/input-policy/examples/fnd-001.json) carries the archive digests. | The guest's pacman database. |
| Debian 13 trixie amd64 | [Debian archive import 2026-12-15 02:52:09 UTC](https://snapshot.debian.org/archive/debian/20261215T025209Z/), `main/binary-amd64`. Use the exact Release and package-index digests in the same OSB-001 fixture, not the current suite. | The guest's dpkg database. |

The [FND-003 boundary at merged #150](https://github.com/Astraive/Ferox/blob/ea2075ca5a7ea7dff82e43c05d944bb93c8eca8e/docs/architecture/host-package-transaction-boundary.md)
keeps one native authority per root. A package catalog, profile intent or file
visible through an alias is not itself evidence that the installed database
assigns that path to a package.

## Capability scorecard

| Required local inspection | Arch-derived route | Debian route | Evidence to retain if subsequently run |
| --- | --- | --- | --- |
| Identify the package that owns Bash's binary | `pacman -Qo -- /usr/bin/bash` reads the installed database; no repository sync or files-download query. See [pacman query options](https://man.archlinux.org/man/pacman.8#QUERY_OPTIONS). | Use `dpkg-query -L bash` to locate the binary in Bash's local file list; use `dpkg-query -S /usr/bin/bash` if that is the exact listed spelling, or `dpkg-query -S /bin/bash` if only that spelling is listed. Don't assume an alias created by usr-merge or use a glob. See [dpkg-query commands](https://manpages.debian.org/trixie/dpkg/dpkg-query.1.en.html#COMMANDS). | Queried path, native owner, exit status and guest root identity. If no unambiguous binary path or owner is listed, hold that result rather than guessing. |
| Read a local system service's runtime state | `systemctl --system show --property=LoadState,ActiveState,SubState systemd-journald.service` against the identified guest manager. | Same read-only systemd route in the identified Debian guest. | Record the named unit, returned properties, exit status and guest identity; preserve inactive or failed as observed states. If the manager is unreachable or properties are missing, hold this row. A unit file, preset, or enablement result doesn't establish runtime state. See [systemctl show](https://www.freedesktop.org/software/systemd/man/257/systemctl.html#show%20PATTERN%E2%80%A6%7CJOB%E2%80%A6). |
| Inspect guest block devices | `lsblk --list --output NAME,TYPE,RO`. | Same util-linux route. | Record the returned columns from guest sysfs/device data, not host disks. `RO` is the block device flag, not a mount option. Do not infer a device merely because a fixture expects one. See [lsblk v2.41.3 reference](https://github.com/util-linux/util-linux/blob/v2.41.3/misc-utils/lsblk.8.adoc). |
| Identify the guest root mount | `findmnt --kernel --target / --output TARGET,SOURCE,FSTYPE,OPTIONS`. | Same util-linux route. | Record the kernel mount row for `/` from the guest mount namespace, not configured entries in fstab. A root on a non-block source need not match an `lsblk` row. See [findmnt v2.41.3 reference](https://github.com/util-linux/util-linux/blob/v2.41.3/misc-utils/findmnt.8.adoc). |

The tool references establish command semantics, not package presence,
installed versions, device contents or this guest's state.

## Paper observations

| Case (both pinned bases, scored separately) | First changed condition | Required actions | Optional workflows |
| --- | --- | --- | --- |
| Reference | Local prerequisites intact; desktop and network are available only as comparison conditions. | All four routes described locally; no required action depends on either layer. | A graphical disk view would need a desktop session and viewer; an authenticated remote dashboard would need network and a remote account. Both are out of scope; no observed availability. |
| Headless and offline | Reset to the same reference; remove desktop and network access, retain the already available local terminal, guest package database, manager and kernel metadata. | Same four routes remain described through the local terminal. No remote login, remote package query or GUI is required. | The desktop-only view and authenticated remote dashboard are unavailable. Their loss does not remove the native device/mount or status inspection. |
| Headless and offline, without the local manager | Start from the headless case; only the system manager becomes unreachable. | **Hold** service status; package ownership, block-device and root-mount routes remain described. | Both optional workflows stay unavailable. No GUI, remote account, service restart or static enablement substitutes for live state. |

This compares availability of a route, not a successful command result. If the
local account, native database, sysfs or mount metadata is unavailable, record
the affected route as held rather than substituting an external dashboard or
inspecting a different root.

## Reproduce the paper classification

From the Git repository root, use the [six-case fixture](examples/osb-003.json).
The replay checks the source Git objects and snapshot identities, then scores
each required action without making desktop or network prerequisites. It runs
only Python and read-only Git queries; it does not invoke guest inspection
commands.

```sh
python3 - <<'PY'
import json
import subprocess
from pathlib import Path


def git(*args):
    return subprocess.check_output(("git", *args), text=True).strip()


path = Path("docs/architecture/base-candidates/examples/osb-003.json")
fixture = json.loads(path.read_text(encoding="utf-8"))
assert (fixture["ticket"], fixture["scope"], fixture["execution"]) == (
    "OSB-003", "paper-only", "Not run"
)
inputs = {}
for key, pin in fixture["pins"].items():
    ref = pin["revision"] + ":" + pin["path"]
    assert git("rev-parse", ref) == pin["blob"], key
    if key != "packagePolicy":
        inputs[key] = json.loads(git("show", ref))
arch = inputs["archive"]["cases"][0]["packageSnapshot"]
debian = inputs["bootstrap"]["routes"]["debian"]
assert fixture["bases"]["arch"] == {
    "architecture": arch["architecture"], "snapshot": arch["date"],
    "ownershipTool": "pacman",
    "indexSha256": {item["repository"]: item["sha256"] for item in arch["indexes"]},
}
assert inputs["bootstrap"]["routes"]["arch"]["snapshot"] == arch["date"]
assert fixture["bases"]["debian"] == {
    "architecture": "amd64", "snapshot": debian["snapshot"],
    "ownershipTool": "dpkg-query",
    "indexSha256": {"inRelease": debian["inReleaseSha256"],
                    "mainAmd64PackagesXz": debian["mainAmd64PackagesXzSha256"]},
}
requirements = {
    "package-ownership": "nativeDatabase",
    "service-status": "systemManager",
    "block-devices": "sysfs",
    "root-mount": "procMountInfo",
}
options = {
    "graphical-disk-view": "desktop",
    "authenticated-remote-dashboard": "network",
}
scenario_changes = {
    "reference": {},
    "offline-headless": {"desktop": False, "network": False},
    "offline-no-manager": {"desktop": False, "network": False, "systemManager": False},
}
required_cases = {(b, s) for b in fixture["bases"] for s in scenario_changes}
seen = set()
for case in fixture["cases"]:
    key = case["base"], case["scenario"]
    assert key in required_cases and key not in seen, case["id"]
    seen.add(key)
    assert case["id"] == "-".join(key) and case["changes"] == scenario_changes[key[1]]
    context = fixture["reference"] | case["changes"]
    held = [action for action, needed in requirements.items()
            if not (context["terminal"] and context[needed])]
    unavailable = [action for action, needed in options.items() if not context[needed]]
    verdict = "hold-" + "+".join(held) if held else "all-local-routes-described"
    assert case["expected"] == {
        "verdict": verdict, "heldActions": held, "unavailableOptional": unavailable,
    }, case["id"]
    print(case["id"], verdict, "optional unavailable:", ", ".join(unavailable) or "none")
assert seen == required_cases
PY
```

Expect separate reference and headless verdicts for Arch and Debian:
`all-local-routes-described` in both, with the two optional workflows first
becoming unavailable in the headless case. Each no-manager control must
output `hold-service-status`, retaining the other described routes. The
reviewer should verify the guest assumptions and literal native command
semantics, rerun the replay, and attach a dated decision or hold to #12.

**Recommendation and trade-off:** keep all four inspections local and treat
the graphical view and remote dashboard as conveniences only. The Arch and
Debian cases have no paper capability gap when the common prerequisites hold;
their ownership query and path spelling differ. Keeping the utilities and a
usable local terminal adds a small amount of guest tooling to check later;
a desktop or remote account would add an avoidable dependency. Do not pick a
base on this comparison alone.

**Prepared:** 2026-12-17 UTC, Sol 6.2 High. **Independent reviewer:** pending;
record the dated verdict, exact read revisions and any dissent. No dissent
has been solicited or resolved by this draft. **Remaining decision owner:**
the Ferox project owner on [FND-001](https://github.com/Astraive/Ferox/issues/5).
No distribution choice, installed package list, security or release decision,
support statement, or [F0 acceptance](https://github.com/Astraive/Ferox/issues/8)
is implied.
