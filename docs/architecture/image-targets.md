# Image targets

[image/targets.json](../../image/targets.json) lists what a Ferox image may be planned for. A target is a combination of architecture, package layer, firmware and boot loader. The list is a plan for the first image. It does not say that any computer is supported. The [evidence matrix](target-contract/boot-and-recovery-evidence-matrix.md#f1-targets) names the machines on which F1 tests the two included rows, and says whether the owner has accepted them.

| Row | Decision | Loader |
| --- | --- | --- |
| `x86_64-bios` | Included | Syslinux |
| `x86_64-uefi` | Included | systemd-boot, Secure Boot off |
| `x86_64-uefi-secure-boot` | Excluded: nothing in the image is signed for it | |

Each row names its decision, the document that explains it, the packages and profile files of its loader, and the firmware files that a virtual machine test needs. `amd64` is the one declared alias of `x86_64`. Both the original and the resolved name are recorded.

## Preview a plan

```sh
python3 scripts/check-image.py plan                        # the boot modes of image/profile
python3 scripts/check-image.py plan --firmware bios
python3 scripts/check-image.py --architecture amd64 plan
```

The command reads the policy, the [input lock](image-input-lock.md) and the profile. It downloads and writes nothing. A plan is complete, or there is none.

| Code | Meaning |
| --- | --- |
| `unknown-architecture` | Nobody declared this spelling. There is no guess. |
| `mismatched-packages`, `mismatched-loader` | Known parts that do not belong together. |
| `unsupported-firmware` | No row has this firmware. |
| `out-of-scope` | A row has it, and a recorded decision leaves it out. The document is named. |
| `missing-loader-input` | The row is included, but the lock or the profile lacks one of its inputs. |
| `fixture-unavailable` | The row is included, but this computer lacks the test firmware. Only `fixtures` reports it. The scope does not change. |

## Packages and roots

`check-image.py root --root DIR` reads a root's own package records. It accepts a root with the package format of the base and with exactly the locked versions, and names the namespace, such as `arch:build`. A Debian root is refused although it has the same architecture. Neither root is written to.

`check-image.py packages --cache DIR` compares each locked package file with its digest and looks for programs in it. A package for `any` architecture is data and may hold none. A native package may only hold programs for the target. Some files are programs for another processor mode on purpose, such as the 32-bit parts of GRUB and Syslinux. Their directories are listed under `foreignCode`, each with its reason. Compressed firmware, static libraries and programs without an ELF header are not examined. The loader of each included row is also read: its program has to be one for that firmware and processor, before a boot catalog is written.

`check-image.py iso FILE` shows how each planned firmware would find its loader in a finished ISO, on an optical disc and on a USB drive, and refuses a file that lacks one of these entries. It compares the settings and the roots with [what is approved](image-medium.md#the-ways-in), and follows both ways to their files, as every build does:

- the catalog entry has to lie inside the medium and lead to a loader for that firmware and processor;
- every file that the loader's entry names has to be there, and for BIOS also `ldlinux.c32` and each library that a module of the loader needs;
- the entry has to look for this medium, and name it once;
- the digest beside the packed root has to be that of the root, since the start compares the two;
- both ways have to end at the same kernel, initramfs and root. The UEFI loader reads copies in its own partition, so the bytes are compared.

This reads files. Only a [boot test](../guides/build-and-boot-the-first-image.md#test-it) shows that something starts.

## Used by

The [toolchain workflow](../../.github/workflows/check-toolchain.yml) runs `plan`, `root` and `packages` on the real profile, build root and package files. A test keeps the policy, the profile, the lock and the virtual machine tests in agreement. `scripts/build-iso.sh` runs `plan` before it acquires anything, `packages` before it unpacks anything, and `root` before it assembles the image, and stops when one of them refuses. The receipt names the planned rows. `iso` runs on the finished file, before it gets its name. Only tests call the check that lets a single package in from another root.

Evidence: [BLD-007](../../tests/evidence/records/bld-007.json), [OSB-029](../../tests/evidence/records/osb-029.json), [OSB-030](../../tests/evidence/records/osb-030.json), [OSB-031](../../tests/evidence/records/osb-031.json), [OSB-032](../../tests/evidence/records/osb-032.json) and [OSB-033](../../tests/evidence/records/osb-033.json).
