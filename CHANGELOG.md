# Ferox Changelog

## Unreleased

- Established the repository and published the initial design documentation.
- Added a prototype live image with a disk installer, a pinned build and virtual machine tests. See the [guide](docs/guides/build-and-boot-the-first-image.md).
- Accepted Arch Linux, from the package snapshot of 15 December 2026, as the base of the first image. See the [input policy](docs/architecture/image-input-policy.md).
- The live initramfs holds only the drivers that the start needs, is about 26 MB smaller, and is [checked](docs/architecture/early-boot.md) on every build.

No software releases have shipped.
