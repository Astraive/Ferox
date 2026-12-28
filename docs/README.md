# Ferox Documentation

Ferox is at the design stage, with a first prototype image. Start with the product vision, then read the architecture and profile catalog.

- [Product Vision](product/vision.md)
- [Ecosystem Architecture](architecture/ecosystem-architecture.md)
- [Boot and recovery evidence matrix](architecture/target-contract/boot-and-recovery-evidence-matrix.md)
- [Host and package contract v1](architecture/host-package-transaction-boundary.md): who approves, applies and recovers a package change.
- [Rust workspace](architecture/rust-workspace.md): the 16 crates of Ferox's own management code, what each may use, and the contracts between them.
- [Profile Catalog](profiles/profile-catalog.md)
- [Naming conventions](standards/naming-conventions.md)
- [Project management](project/management/README.md): issue intake, milestones, project views and acceptance evidence.
- [First image guide](guides/build-and-boot-the-first-image.md): build, test, install and restore the prototype.
- [Image input lock](architecture/image-input-lock.md): the exact inputs of an image, and what a change of them means.
- [Live session](architecture/live-session.md): who logs in, how administration works and which services start, with a reason for each.
- [Live state](architecture/live-state.md): where a live session writes, and how long it lasts.
- [Live terminal](architecture/live-terminal.md): shell, language, clock and the declared consoles.
- [Image targets](architecture/image-targets.md): what an image may be planned for, and how other requests are refused.
- [Test targets](architecture/hardware-targets.md): which machines Ferox may be tested on, what each has to show, and what a request has to say. Proposed.
- [Image toolchain](architecture/image-toolchain.md): the pinned tools of the build root, and how to check them.
- [Image input admission](architecture/image-input-admission.md): how the locked files are found, verified and handed to a build.
- [The root of the image](architecture/image-root.md): why every path is there, and how the root is tried, frozen and packed.
- [The medium](architecture/image-medium.md): its identity, its files and their places, planned and read back.
- [Clean builds](architecture/clean-builds.md): how builds stay apart, what they normalize, and how two of them are compared.
- [Redistribution ledger](architecture/redistribution-ledger.md): what an image passes on, and what still needs a review.
- [Kernel baseline](architecture/kernel-baseline.md): which kernel the first image uses, where it comes from and what it is for.
- [Kernel patch series](architecture/kernel-patches.md): when Ferox may change the kernel. It does not today.
- [Early boot](architecture/early-boot.md): what has to work before the live root is mounted, and what the initramfs holds.
- [Installed system](architecture/installed-system.md): where an installation writes, what it leaves out, and who decided what.
- [Rollback boundary](architecture/rollback-boundary.md): what a restore takes back, and what stays.
- [Installation and recovery ledger](project/evidence/f2-ledger.md): which run answers which ticket, and what the older ticket drafts are called now.
- [Live root](architecture/live-root.md): how the initramfs finds, checks and mounts the root, and where a start stops.
- [Early mounts](architecture/early-mounts.md): what the initramfs checks before it looks for the root, and what survives the switch to it.
- [Boot diagnostics](architecture/boot-diagnostics.md): one bounded record of how far a start came, without values of the computer that ran it.
- [Look at the live system by hand](guides/manual-base-inspection.md): harmless checks with the base's own tools, without a network.
- [Contributor evidence preflight](guides/contributor-evidence-preflight.md): verify scope and reproduce sample receipts from a fresh checkout.
