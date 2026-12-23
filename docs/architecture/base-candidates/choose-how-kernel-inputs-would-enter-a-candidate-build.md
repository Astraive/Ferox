# OSB-006: Kernel sourcing decision draft

Paper study for [OSB-006](https://github.com/Astraive/Ferox/issues/14),
2026-12-17 UTC. The comparison inherits [OSB-001's bootstrap target](map-the-route-from-empty-staging-to-a-native-root.md)
at revision `94cde6abe0f78b7bd5d88ec68f4a76a0e8efe729`: an x86_64 minimal
guest with a local root, an offline assembly path and a native shell without a
desktop. Exclude optional hardware and out-of-tree modules from the reference
comparison. This is an input decision draft, not a kernel build, a boot test,
source admission or a base/signing/distribution commitment.

## Pinned reference paths

| Route | Configuration visibility | Matching module evidence | Maintenance obligation |
| --- | --- | --- | --- |
| **Arch package**, `linux`/`linux-headers` `7.3.8.arch1-1`, from [Arch Archive core x86_64, 2026-12-15](https://archive.archlinux.org/repos/2026/12/15/core/os/x86_64/) | [Pinned packaging revision](https://gitlab.archlinux.org/archlinux/packaging/packages/linux/-/tree/3c3f38b334fefd8672a745012aa86a31d6167a27) exposes `config.x86_64`. Compare it with the effective `build/.config` indexed in matching headers; the packaging config alone need not equal the final config. | The package files index binds `vmlinuz`, `modules.order`, `modules.builtin` and 6,574 module paths to `7.3.8-arch1-1`, and indexes `Module.symvers` in the matching headers. These are archive entries, not checks of extracted or loaded modules. | Track distro updates, retain exact archives, matching headers as needed, config, provenance and ownership, and review the changed kernel/module/initramfs set as a unit. Rely on the package maintainer for kernel packaging, not Ferox input acceptance. |
| **Debian package**, `linux-image-6.12.117+deb13-amd64_6.12.117-1_amd64.deb` in [trixie snapshot `20261215T025209Z`](https://snapshot.debian.org/archive/debian/20261215T025209Z/) | The matching image package's `boot/config-6.12.117+deb13-amd64` is visible in the snapshot's `Contents-amd64.gz`. The package index identifies source as `linux-signed-amd64 (6.12.117+1)`; the name is not a signature verification result. | The contents index ties the corresponding image, `modules.order`, `modules.builtin` and 4,230 module paths to `6.12.117+deb13-amd64`. Use matching headers and symbol metadata if later scope includes out-of-tree modules. | Track Debian revisions and relevant supported update sources; retain the pinned binary, matching artifacts and source provenance. This one snapshot is not a maintained-update policy. |
| **Kernel.org source with empty patch queue**, [stable `v6.12.117`](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tag/?h=v6.12.117), commit `d3417611a3b40b7f04a29e558cebac2bf69889d7` | The proposal keeps the intended config and the effective generated `.config` with its reviewed toolchain and input record; the upstream tag provides Kconfig and code, not a chosen effective config. | A future source build must generate a kernel and its module/built-in inventory from the same build. Do not reuse a distro's modules because its version contains `6.12.117`. No source build, effective config or source-generated module inventory exists in this study. | Ferox would own config and toolchain changes, tracking and updating upstream stable fixes, rebuilding, recording input and output identities, module/initramfs packaging, and artifact maintenance. An empty patch queue avoids local patch porting, not these obligations. |

The [fixture](examples/osb-006.json) pins package-index checksums and file-list
checksums separately. The Arch `core.db` identity matches FND-001's existing
source record. The Debian `Packages.xz` identity matches OSB-001; the snapshot
`InRelease` lists the recorded `Packages.xz` and `Contents-amd64.gz` hashes.
The upstream tarball hash is from the [Kernel.org checksum list](https://cdn.kernel.org/pub/linux/kernel/v6.x/sha256sums.asc).
The lookups record archive metadata and config visibility, not verified
package payloads, signature chains, licensing or redistribution rights. The
Arch packaging config marks virtio PCI, virtio block and ext4 built-in; those
are source configuration observations. Debian's contents index lists the
virtio block and ext4 module files; whether the matching config includes
virtio PCI is unverified here. Neither path has a verified guest boot.

Treat the kernel, effective config, module tree, built-in inventory, and
initramfs inputs as one record. A matching release string alone cannot show
that modules were built against the same kernel, config and applicable ABI.
The upstream [kbuild module documentation](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/Documentation/kbuild/modules.rst?id=d3417611a3b40b7f04a29e558cebac2bf69889d7)
explains the matching configuration/headers requirement and
`Module.symvers` when module versioning is enabled. For the minimal guest,
check the chosen virtual storage, filesystem and console requirements against
the effective config and inventory; either built-in or a matching module can
satisfy an applicable requirement, but a needed early module also has to be
present in initramfs. An indexed path does not establish any of this at runtime.

## Contrasting case: inventory removed, same kernel filename

Start from the same candidate pins, config reference and kernel image name;
withhold the matching module inventory. The first missing evidence is the
release-bound inventory and its association with this kernel. The result is
**hold: missing module inventory** for either distro input or an unpatched
source route. An inventory for a different release, or one labelled with the
same release but not bound to this binary/configuration, is a separate
**hold: module mismatch**. Missing config or a moving selector also blocks.
Do not substitute host modules, guess from a filename or reuse a newer package.

### Repeat the paper review

Check the pinned OSB-001 fixture and public index references above. Replay from
the repository root; the source-path example is deliberately synthetic
(`paper-source-example`), including in the reference case. A fully populated
reference is only `paper-reference-only`, never candidate approval.

```python
import json
import subprocess
from pathlib import Path

p = Path("docs/architecture/base-candidates/examples/osb-006.json")
record = json.loads(p.read_text(encoding="utf-8"))
revision = record["pinnedBootstrapRecord"]
route_file = p.with_name("osb-001.json")
base = json.loads(subprocess.check_output(["git", "show", f"{revision}:{route_file}"]))
routes = record["candidates"]
assert record["scope"] == "paper-only" and record["approval"] == "not-recorded"
assert routes["arch-package"]["snapshot"] == base["routes"]["arch"]["snapshot"]
assert routes["debian-package"]["snapshot"] == base["routes"]["debian"]["snapshot"]
assert routes["debian-package"]["indexSha256"] == base["routes"]["debian"]["mainAmd64PackagesXzSha256"]
arch_source = p.parent / base["routes"]["arch"]["inputRecord"]
source_path = arch_source.resolve().relative_to(Path.cwd())
fnd = json.loads(subprocess.check_output(["git", "show", f"{revision}:{source_path}"]))
source_case = next(c for c in fnd["cases"] if c["id"] == base["routes"]["arch"]["inputCase"])
arch_core = next(i for i in source_case["packageSnapshot"]["indexes"] if i["repository"] == "core")
assert routes["arch-package"]["indexSha256"] == arch_core["sha256"]
upstream = routes["upstream-source"]
assert upstream["patchQueue"] == [] and upstream["actualBuildOutputs"] is None
assert upstream["release"] == "paper-source-example"

for case in record["cases"]:
    candidate = routes[case["candidate"]]
    assert case["image"] == candidate["kernelImage"]
    inventory = case["inventory"]
    if not case["pinnedInput"]:
        verdict = "hold-unpinned-input"
    elif case["configPath"] != candidate["configPath"]:
        verdict = "hold-missing-config"
    elif inventory is None:
        verdict = "hold-missing-module-inventory"
    elif (inventory["release"] != candidate["release"]
          or inventory["path"] != candidate["inventoryPath"]
          or inventory["pairsWithKernel"] is not True):
        verdict = "hold-module-mismatch"
    else:
        verdict = "paper-reference-only"
    assert verdict == case["expected"], (case["id"], verdict)
    print(case["id"], verdict, sep=": ")
```

## Recommendation and review ownership

Prefer a pinned **distribution kernel package** for the first candidate
proposal: Arch aligns with the proposed native package ownership model;
Debian is a viable equivalent input path under its own package manager.
The distro route reduces custom build and maintenance work but cedes direct
control of kernel config and update cadence. An unpatched upstream source
build is meaningful if configuration control or an independently reproducible
binary is required; that route costs Ferox the build and maintenance evidence
not present here. The comparison does not select an operating-system base.

An independent planning reviewer approved this study on 17 December 2026
([review](https://github.com/Astraive/Ferox/pull/268#issuecomment-7805948415)). The base has been accepted
since; the [kernel baseline](../kernel-baseline.md) is a proposal. The Ferox build
maintainer owns collecting the exact artifacts and compatibility evidence; the
Ferox owner owns the pending sourcing decision. This does not amend
[FND-001](https://github.com/Astraive/Ferox/issues/5) or sign off [F0](https://github.com/Astraive/Ferox/issues/8).
