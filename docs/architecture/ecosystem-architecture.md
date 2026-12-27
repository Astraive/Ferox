# Ferox, Scud and Glint

> Planning baseline. Proposed components, workflows, and command examples are not statements of delivered functionality.

Three independent projects with separate release lifecycles. Ferox integrates Scud as the default package engine and Glint as the default desktop customization experience.

## Project references

- [Ferox — operating system](https://github.com/Astraive/Ferox)

- [Scud — package engine](https://github.com/Astraive/Scud)

- [Glint — desktop platform](https://github.com/Astraive/Glint)

## Boundaries

| Capability | Owner |
| --- | --- |
| Linux host, installer, kernel, hardware, system profiles, recovery and enterprise provisioning | Ferox |
| Package adapters, repository trust, package transactions and isolated userlands | Scud |
| Desktop customization, widgets, themes, animations and platform adapters | Glint |
| Cross-project system update coordination | Ferox calls Scud and coordinates Glint compatibility |
| Theme distribution | Glint and independent theme registry `glint-library` |

## Architecture invariants

- Ferox remains fully usable without a graphical desktop. Glint is the default desktop integration, not an exclusive desktop environment.

- Glint works independently on Windows, macOS and other Linux distributions, including supported Wayland/X11 compositors and desktop environments.

- Scud standalone Linux operation is recommended but not yet explicitly confirmed as a requirement.

- Foreign package ecosystems must remain isolated from native host system package ownership.

- Versioned interfaces and compatibility tests should replace hard-coded dependencies between the projects.

## Proposed implementation sequence

Scud host and foreign package adapter prototype; Ferox bootable base and recovery; Glint platform runtime in parallel; integrate profiles and default Glint experience; stabilize workstation and server capabilities; pursue enterprise support only after operational maturity.

## Open decisions

The base of the first image is decided: Arch Linux, from the package snapshot of 15 December 2026 ([input policy](image-input-policy.md)). Release channels, exact repository naming, licensing details, trademark availability, Scud standalone support, and inter-project APIs remain to be finalized. How Ferox itself is divided into crates, and their local protocol, is in [the Rust workspace](rust-workspace.md).
