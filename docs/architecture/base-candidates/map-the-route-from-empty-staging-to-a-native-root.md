# OSB-001: Offline bootstrap routes to a native root

This is the paper study for [OSB-001](https://github.com/Astraive/Ferox/issues/10),
not a base decision or image build. Use the same comparison target: an empty
x86_64 staging root, a local package database, a native shell reachable without
a desktop, and no network during assembly or shell access. Debian calls this
architecture `amd64`. The first-shell handoff below is to the staged userspace,
not a VM login, installer check, or evidence that media boots.

## Dependency diagram

```text
                       builder already has native tooling?
                         yes                 no
                          |            independently pinned seed
                          |            + native tool bundle
                          +----------------------+
                                                 v
published native inputs --> verify, retain and transfer read-only
                                                 |
                    reviewed toolchain + local repository/closure
                            /                                 \
       Arch: stage profile overlay             Debian: debootstrap -> dpkg
             then pacstrap -> pacman
                            |                                  |
    staged packages + pacman database         configured packages + dpkg database
                            |                                  |
                staged native shell                  staged native shell
```

Every arrow after transfer is offline. Pre-fetch is separate: verify the exact
indexes, package bytes, required authentication material and sources before
detaching the network. A package list, archive cache or seed alone is not a
build input set.

| Handoff | Arch candidate | Debian 13 alternative |
| --- | --- | --- |
| Independent builder seed | The [FND-001 source example](../input-policy/examples/fnd-001.json) pins the Arch Boxes seed `v20261215.640028`, checksum and upstream key. Use a disposable derivative of that seed, with pinned `pacman` and `arch-install-scripts` (provides `pacstrap`), dependencies and keyring admitted before network removal. For the lab ISO only, stage Archiso `92-1` and its build-only tools here, not in the candidate root by inference. | An independent reviewed Debian builder can start from the Debian 13.8.0 amd64 [netinst checksum list](https://cdimage.debian.org/debian-cd/13.8.0/amd64/iso-cd/SHA256SUMS), plus a separately retained builder bundle with [debootstrap 1.0.141](https://sources.debian.org/src/debootstrap/1.0.141/), its helpers, extraction tools, privilege/filesystem support and Debian archive keyring. The netinst ISO alone is not asserted to contain all tools or the target closure. Verify its checksum list signature and exact image bytes before using it. Neither Debian seed nor bundle was prepared or run here. |
| Native repository transfer | Take the `core` and `extra` indexes for `x86_64` from the `2026-12-15` Arch Linux Archive, as pinned by FND-001. Retain the resolved native packages, signatures and matching source/notice inventory. Give the disposable Arch builder a read-only local mirror and a scratch-local configuration with no remote fallback. | Take `trixie/main` for `amd64` (and applicable `all`) from the [2026-12-15 02:52:09 UTC Debian snapshot](https://snapshot.debian.org/archive/debian/20261215T025209Z/). Retain the authenticated `InRelease` and index, exact `.deb` closure and matching source/notice inventory. Feed the builder a read-only local replica, or a retained download tarball in addition to the authenticated metadata. The scope is a base comparison, not a proposal to omit a security channel from a maintained image. |
| Empty root to package database | In the Arch builder, `pacstrap` delegates to native `pacman` against the staging path with the retained indexes, package set and configured keyring. [Archiso v92's package stage](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/archiso/mkarchiso#L348-L377) follows this boundary after staging the profile overlay. Resolve the proposed Ferox package set under its own approved lock; the lab profile is not that set. Keep native ownership with the installed root. | In the Debian builder, [debootstrap's `minbase` route](https://manpages.debian.org/trixie/debootstrap/debootstrap.8.en.html) takes the pinned local input, extracts and configures the native userspace, leaving dpkg ownership records. A consumed download tarball supplies bytes but does not replace the independent `debootstrap` tool or its archive trust checks. |
| First native shell | Inspect the staged userspace and its pacman database, then use the target shell from the staged root under controlled local execution. Boot-loader, kernel, media and login evidence remain separate. | Inspect the staged userspace and its dpkg database, then use the target shell from the staged root under the same controlled local execution. Boot-loader, kernel, media and login evidence remain separate. |

The Debian snapshot's `InRelease` and `main/binary-amd64/Packages.xz` bytes
were matched to the identities in the [paper fixture](examples/osb-001.json).
The published netinst checksum line identifies a possible independent seed;
it is not an observation of those image bytes. No Debian signature chain,
complete package/source closure or execution was verified here.

## Where the Arch observations end

- **Builder preparation:** The pinned Arch Boxes guest was an already native
  seed. Preparing its disposable builder with native tools and transferring a
  pinned mirror were prerequisites outside the empty target root. The seed's
  existing tools do not show that an arbitrary host can bootstrap with nothing.
- **Stock reference:** The Archiso `92-1` lab run used the unchanged upstream
  [v92 baseline package list](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/configs/baseline/packages.x86_64).
  With no guest network and the retained mirror read-only, a separate empty-root
  preflight resolved 204 native packages. The stock build then started from
  blank staging, [copied the profile overlay](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/archiso/mkarchiso#L319-L323)
  before its [package phase](https://github.com/archlinux/archiso/blob/8e3ead17e1e5cfde503534d23be918b8787d3dd3/archiso/mkarchiso#L1859-L1863),
  and installed 204 packages. The count is specific to that upstream profile
  and snapshot. It is not a builder-tool dependency count, a Ferox package or
  source closure, or a Debian comparison result.
- **Diagnostic versus Ferox:** Earlier stock runs stopping before ISO output,
  and a separate profile variant used to diagnose packing, are not additional
  stock successes. The independently checked stock artifact is a laboratory
  reference only; its bytes and receipts are not published here. No diagnostic
  or stock result supplies Ferox boot, package trust, licensing or phase-gate
  evidence.

## Contrast: remove the host's native package tool

With the same retained packages and no host `pacman`, Arch stops before
`pacstrap` can populate the root. Extracting the archives alone cannot perform
the native transaction or produce its ownership records. With no host
`debootstrap` toolchain, Debian stops before extraction and configuration;
retained `.deb` bytes are not a toolchain. An independently pinned native
builder seed **and** its reviewed matching offline tool bundle restore the
missing prerequisite, not the assembly verdict. No cross-manager writes,
moving mirror, or implicit download fills the gap.

### Repeat the paper review

Read the linked source revisions, compare the hashes in the fixture (the
Arch inputs come from the existing FND-001 case), then replay from the
repository root with Python. These are classifications of synthetic inputs,
not boot or installed-shell results.

```python
import json
from pathlib import Path

p = Path("docs/architecture/base-candidates/examples/osb-001.json")
record = json.loads(p.read_text(encoding="utf-8"))
assert record["scope"] == "paper-only"
arch = record["routes"]["arch"]
fnd = json.loads((p.parent / arch["inputRecord"]).read_text(encoding="utf-8"))
reference = next(case for case in fnd["cases"] if case["id"] == arch["inputCase"])
assert reference["upstreamSource"]["revision"] == arch["archisoSourceRevision"]
assert reference["packagingSource"]["revision"] == arch["archisoPackageRevision"]
assert reference["packageSnapshot"]["date"] == arch["snapshot"]
assert "arch-boxes-" + reference["labReference"]["release"] == arch["seedIdentity"]

for case in record["cases"]:
    route = record["routes"][case["route"]]
    seeded = case["seedIdentity"] == route["seedIdentity"] and case["seedToolsReady"]
    if not (case["hostToolsReady"] or seeded):
        actual = [route["bootstrapTool"], "hold-native-tools"]
    elif not case["offlineInputsReady"]:
        actual = ["local-repository", "hold-offline-inputs"]
    else:
        actual = ["staged-native-shell", "route-described-only"]
    assert actual == case["expected"], (case["id"], actual)
    print(case["id"], *actual, sep=": ")
```

Arch remains the proposed route because it aligns with the proposed native
package ownership boundary, at the cost of retaining a coherent rolling
snapshot and complete offline inputs. Debian is credible if Ferox changes
that boundary; its stable suite does not remove the seed, trust or closure
requirements. The Ferox build maintainer and independent reviewer still own
the input and offline-replay review, and the owner owns the base decision.
Nothing here changes [FND-001](../image-input-policy.md) or
[F0](https://github.com/Astraive/Ferox/issues/8).
