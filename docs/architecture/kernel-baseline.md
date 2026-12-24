# Kernel baseline

**Accepted on 24 December 2026:** the first image uses Arch's `linux` package 7.3.8.arch1-1 from the pinned snapshot, unchanged. Ferox adds no patch and no configuration option. The prototype is built with this kernel, by the route that [OSB-006](base-candidates/choose-how-kernel-inputs-would-enter-a-candidate-build.md) recommended.

**Basis:** the project owner was asked "Should I record that Ferox's first image uses Arch's standard Linux kernel, unchanged?" and answered "Record it", in their chat with Claude, which wrote this page. They had already accepted Arch Linux as the base, with its packages fixed to the snapshot of 15 December 2026; [pull request 296](https://github.com/Astraive/Ferox/pull/296) records that for [FND-001](https://github.com/Astraive/Ferox/issues/5). This is the decision of [SYS-001](https://github.com/Astraive/Ferox/issues/59).

The answer settles the kernel. The lists of facilities, targets and exclusions below follow from this package and from the first virtual machines. They were prepared for review and checked by programs; the owner did not go through them line by line, and correcting one needs no new decision about the kernel.

This is not a hardware support statement, a release or a milestone sign-off.

The decision is written as records that a program checks:

| File in [image/kernel](../../image/kernel/) | What it holds | Who writes it |
| --- | --- | --- |
| `baseline.json` | The package, its recipe, its sources and the digests of what is inside | The workflow |
| `config.x86_64` | The effective configuration, byte for byte | The workflow |
| `config-differences.txt` | Every option that differs from upstream's `x86_64_defconfig` | The workflow |
| `review.json` | Facilities, targets, exclusions, evidence, redistribution entries and open questions | Reviewed by hand |
| `patch-series.json` | Ferox's own [patch series](kernel-patches.md), which is empty | Reviewed by hand |

## Where the kernel comes from

The [workflow](../../.github/workflows/check-kernel-records.yml) starts from the pinned indexes and follows the kernel back to its sources. Each step must match, or it fails.

1. pacman checks the digest and the packager's signature of `linux` and `linux-headers`. The digest of `linux` is the one in the [input lock](image-input-lock.md).
2. The build record inside both packages gives the SHA-256 of the recipe. The `PKGBUILD` in Arch's packaging repository at the package's tag has exactly that digest.
3. The recipe names two sources with their digests: the upstream release 7.3.8 and Arch's own patch. Both have a good signature by a key that the recipe lists.
4. Unpacked, the upstream release has the same Git tree as the commit of the tag `v7.3.8` in the stable repository. With Arch's patch, it has the tree of Arch's `v7.3.8-arch1`. The patch changes three files.
5. The boot image carries its own configuration. It has the same bytes as the configuration in `linux-headers` and in the recipe.

Nobody rebuilt the binary, so nothing here shows that the sources give the same bytes.

A release label such as `7.3.8-arch1-1` is never an identity. The baseline has a *content* identity (source tree and configuration) and a *build* identity (also the package, recipe, compiler and modules). Another build with the same label is refused, unless it names this baseline in `derivedFrom`; then it is a derivative that needs its own review.

## What the first targets need

The four targets are the virtual machines that the [first image](../guides/build-and-boot-the-first-image.md) was tested in: QEMU with KVM, BIOS (`pc`) and UEFI (`q35`), for the live system and for an installed one. Their live start, installation and restore passed in [this run](https://github.com/Astraive/Ferox/actions/runs/51035506008).

| Need | How the kernel meets it |
| --- | --- |
| Root of the live system | ISO 9660, loop, SquashFS with zstd and OverlayFS as modules; tmpfs built in |
| Boot medium | A read-only optical disc: PIIX IDE as a module on `pc`, AHCI built in on `q35`; `sr_mod` and `cdrom` as modules |
| Installed disk | virtio over PCI, GPT and Btrfs built in; FAT as a module for the EFI partition |
| Console | The first 8250 serial port, built in, from early kernel messages to the login |

`review.json` lists each option and, for a module, its file in the package. Modules for the boot medium and the live root also have to be in the initramfs. The [early boot check](early-boot.md) looks at that on every build.

## What is left out

The configuration differs from upstream's default in 8,381 options. 26 of them serve a facility above. The others are Arch's choices for a general-purpose system, and each falls under one of 16 exclusions, such as sound, graphics, network hardware or laptop functions. They go by the directory of the Kconfig file; the options in it were not studied one by one. An exclusion means that Ferox makes no claim about these options. Most of those drivers are in the package all the same.

```sh
python3 scripts/kernel-records.py reasons   # every difference with its reason
```

The exclusions belong to this one configuration. A local change of an option needs its own entry in `overrides`, with either its consumer or the reason to leave something out.

Still open, with the reasons in `review.json`: which physical computers work, whether the text console on a screen works, whether Ferox will build its own kernel, and which updates an installed system follows. A computer without a row in `targets` is reported as `unverified`, also when a driver for it is in the configuration.

## When the unchanged kernel may stand in

If a kernel with Ferox patches exists one day and cannot be used, the unchanged Arch kernel is the fallback, but only when all of this holds for it:

- the input lock has exactly the reviewed package;
- the configuration is the one that belongs to it;
- an empty patch series was reviewed for its source tree;
- results were observed with this package itself. Results of a patched kernel do not count.

If the package cannot be downloaded, the build stops. A newer package is a new baseline: it needs a new record, a new look at the configuration and new test results.

## Redistribution

This is an engineering record, not legal advice.

| Part | License as declared | Entry |
| --- | --- | --- |
| Kernel package | GPL-2.0-only | Conditional: publish it only together with its corresponding source, which is every part below |
| Upstream release, with its license text `COPYING` | GPL-2.0-only with the Linux syscall note | Conditional: publish it unchanged, as the archive with the recorded digest |
| Arch's patch | GPL-2.0-only | Conditional: the same |
| Configuration and recipe | 0BSD, by the recipe's own license file | Conditional: publish them with the source, so that the build can be followed |

The kernel package has no license text in it, so an image has to carry the GPL's text from elsewhere. The headers package is used only for checking and is not in the image. Firmware packages are separate and have their own licenses. The [draft release](../guides/build-and-boot-the-first-image.md) collects the source of every package, this one included, and puts it beside the ISO. Before the first image is published, a person has to confirm these conditions.

`check` compares this list with the baseline: the entry of the kernel must name every other part and the license text as its source, and each one that is absent is reported by name as a missing answer.

## Check it, or change the kernel

```sh
python3 scripts/kernel-records.py check
```

The tools workflow runs this on every pull request, so an input lock with another kernel fails. After a change of the snapshot, the kernel workflow fails too and prints the right observed files. Review what changed, commit them, and update `review.json` and `patch-series.json` for the new digests.
