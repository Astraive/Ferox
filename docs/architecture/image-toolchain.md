# Image toolchain

[image/toolchain.json](../../image/toolchain.json) pins the tools of the build root: the package and version, and the digest of each file that does the work. Three groups stay apart.

| Group | What it is | Where it is pinned |
| --- | --- | --- |
| `host` | Tools of the Linux computer that starts the build. | Only recorded. They differ between computers. |
| `tools` | Tools of the build root. `image` tools make the ISO. `compile` tools are the compilers for native and Rust helpers. | Here, for one package snapshot and one target. |
| Runtime | What programs in the image need. | The `image` list of the [input lock](image-input-lock.md). |

**No image contains anything these compilers made.** The build is Bash and Python, and archiso compiles nothing. They are pinned for later helpers. Only tests call the functions that run them, on small samples.

## Check a build root

```sh
python3 scripts/check-image.py tools --root DIR               # all tools
python3 scripts/check-image.py tools --use image --root DIR   # a root without the compilers
sudo python3 scripts/check-image.py archivers                 # links, owners and other properties survive a round trip
python3 scripts/check-image.py linkage --root DIR FILE        # a program's libraries, from the target root only
python3 scripts/check-image.py helpers -- COMMAND             # every program and library that a command uses
```

A missing tool, a changed tool, another snapshot and another target are refused under separate codes: `missing-tool`, `changed-tool`, `changed-snapshot` and `mismatched-target`. The check reads the root from outside and starts none of its programs. `scripts/build-iso.sh` runs it for the `image` tools before it assembles the image, and the build receipt keeps the result with the host tools.

A compiler is asked for its target and compared with its pins before it gets a source file. The program `rustc` is only a small starter, so all pinned files of every tool that takes part are compared, in the root that the compiler runs from: rustc, cargo, gcc and binutils for Rust, gcc and binutils for C. Cargo is the one of that root. The compilers see a small fixed environment, so a wrapper, an option or another linker named in the caller's environment has no effect. Where a compiler runs and what it makes programs for are reported as two facts.

## Repeat the cases

The [toolchain workflow](../../.github/workflows/check-toolchain.yml) makes the build root from the pinned inputs, checks it, and repeats the cases in [tests/toolchain](../../tests/toolchain/cases) without network. They are ordinary [evidence cases](../project/management/delivery/evidence-records.md) with records of their own, because their results only repeat where the tools are the pinned ones. On an x86_64 Linux computer:

```sh
sudo tests/toolchain/make-root.sh /var/tmp/ferox-root /var/tmp/ferox-cache /var/tmp/ferox-compilers
sudo unshare --net /var/tmp/ferox-root/usr/bin/arch-chroot /var/tmp/ferox-root \
  /usr/bin/python -B /srv/repository/tests/toolchain/run_cases.py
```

Unmount everything below the root before you delete it.

After a change of the snapshot, `check-image.py tools --write --root DIR` pins what the new root has. Review the difference. Two file names hold a version, those of GCC and of the Rust compiler library, and have to be changed by hand first. A record that no longer matches is printed by the workflow.

Records: [BLD-005](../../tests/toolchain/records/bld-005.json), [OSB-055](../../tests/toolchain/records/osb-055.json), [OSB-056](../../tests/toolchain/records/osb-056.json), [OSB-057](../../tests/toolchain/records/osb-057.json), [OSB-058](../../tests/toolchain/records/osb-058.json), [OSB-059](../../tests/toolchain/records/osb-059.json) and [OSB-060](../../tests/toolchain/records/osb-060.json).
