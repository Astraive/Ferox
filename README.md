# Ferox — Universal power-user Linux distribution

> Planning baseline. Proposed components, workflows, and command examples are not statements of delivered functionality.

**Status:** Vision agreed. A first [prototype image](docs/guides/build-and-boot-the-first-image.md) builds, starts and installs in virtual machines; nothing is released, and no physical computer has been tested. **Package engine:** Scud. **Default desktop customization platform:** Glint.

## Product vision

One OS. Every ecosystem. Every workflow. Full control. One minimal base ISO, composable profiles, workstation and headless/server deployments. Developer productivity, AI, cybersecurity and infrastructure are central; creative, gaming and everyday productivity remain supported. Scud and full system freedom are the main differentiators. Profiles are optional convenience packs, never mandatory workflows; use one generic profile engine, native packages where compatible, isolation where necessary, no forced IDE/desktop or automatic service activation, and no silent personal configuration overwrites. Ferox must support local .zip profile export and import for single, selected or all profiles without requiring a registry.

## Agreed requirements

- 67 composable official profiles (12 development, 15 cybersecurity, 11 AI/research, 10 infrastructure, 11 creative/gaming, 8 productivity).

- No separate OS editions required; support any profile combination with explicit resolution of incompatible host-wide policies, kernel selections, hardware, licensing and service constraints.

- Multi-distribution packages through Scud, with isolated userlands rather than competing package managers writing to the host root.

- Root access, traditional manual administration and optional declarative configuration.

- Minimal base, optional packages and desktop; no mandatory accounts or telemetry.

- System updates, coherent rollback, recovery, hardware support, local/offline workflows and configurable security.

- Workstation, GPU compute, cloud, bare-metal and server installations; enterprise-grade support is a future operational commitment, not a current claim.

- Glint is the default desktop customization integration, not a mandatory compositor or desktop dependency.

## Ownership

Ferox owns the base OS, installer, images, system profiles, kernel and driver management, update/recovery coordination, system configuration, provisioning, security workspaces and fleet integration. Scud owns package lifecycle and ecosystem adapters. Glint owns desktop customization and programmable UI.

## Proposed technical direction (not final)

Arch-derived host, Rust orchestration ([the workspace](docs/architecture/rust-workspace.md) has begun), systemd, Btrfs snapshots, namespaces/OCI, KVM for higher-risk workspaces, Wayland/X11 support, stable snapshots and rolling channels. Enterprise LTS requires independent testing, maintenance and security response.

## Project files

[Vision](docs/product/vision.md) — Current product vision: 67 optional profiles, native-first package management, portable ZIP import/export, registry, architecture, non-negotiable principles and deployment scope.

## Scud engineering specifications

[Scud — environment.md and package.md](https://github.com/Astraive/Scud) — Full execution-environment and universal package management designs. Scud owns the foreign package roots, native solver adapters and execution/exports; Ferox owns profiles and host recovery coordination. See the current Markdown files under Scud's Engineering specifications section.

## Repository Guide

- [Documentation index](docs/README.md)
- [Contributing](CONTRIBUTING.md)
- [Support](SUPPORT.md)
- [Security policy](SECURITY.md)
- [License](LICENSE); the image profile has [files under another license](image/profile/README.md#where-it-comes-from)
