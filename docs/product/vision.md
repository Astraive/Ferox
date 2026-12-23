# Ferox — Product Vision

> Planning baseline. Proposed components, workflows, and command examples are not statements of delivered functionality.

> **Fierce. Untamed. Unrestricted.**
>
> One OS. Every ecosystem. Every workflow. Full control.

| Field | Decision |
| --- | --- |
| Project | Ferox (Ferox Linux) |
| Meaning | Latin: fierce, bold, untamed |
| Product | Universal power-user Linux distribution |
| Package engine | [Scud](https://github.com/Astraive/Scud) (`scud`) |
| Default desktop customization | [Glint](https://github.com/Astraive/Glint) |
| Official profile catalog | 67 composable profiles in six categories |
| Deployment | Laptop, desktop, workstation, headless server, cloud, enterprise |
| Distribution model | One minimal base installation; optional composable profiles |
| Profile portability | Export and import Ferox profile `.zip` archives; no registry required |
| Status | Agreed product vision; implementation details and compatibility still to be validated |

## Contents

- [1. Product identity and scope](#1-product-identity-and-scope)
- [2. Complete profile ecosystem](#2-complete-profile-ecosystem)
- [3. Profiles as a first-class system feature](#3-profiles-as-a-first-class-system-feature)
- [4. Composable profiles and the installation experience](#4-composable-profiles-and-the-installation-experience)
- [5. Community profile registry](#5-community-profile-registry)
- [6. Overall OS architecture](#6-overall-os-architecture)
- [7. Non-negotiable design principles](#7-non-negotiable-design-principles)
- [8. Deployment, reliability and compatibility](#8-deployment-reliability-and-compatibility)
- [9. Decisions and scope boundaries](#9-decisions-and-scope-boundaries)

## 1. Product identity and scope

Ferox is a universal power-user Linux distribution where profiles are composable system capabilities, not separate editions of the operating system. The goal is to give users the freedom of a minimal, customizable Linux installation while making development, AI, cybersecurity, infrastructure, creative work, gaming and everyday productivity available through one coherent platform.

Software engineering, AI, security research, and infrastructure are especially important use cases. Ferox must be practical as a daily-driver development workstation and capable of headless server and enterprise deployments. The broader profile ecosystem is an explicit requirement and must not be reduced to those primary use cases.

A user should be able to install every profile on the same machine without unresolved dependency conflicts. This means package dependencies are isolated or shared safely, and incompatible global configuration choices are surfaced and resolved explicitly. Installing every profile does not imply every service, security policy, driver, or kernel is enabled simultaneously.

Ferox must feel like Arch without ecosystem boundaries, not a new workflow users are forced to learn. Its primary differentiator is Scud and access to multiple Linux package ecosystems with full system control. Profiles are optional convenience packs for bootstrapping, managing and reproducing a setup; they are never a prerequisite for installing packages, running applications or administering the system. A user may choose zero profiles and use Scud and the native Linux tools normally.

Ferox, Scud and Glint are three distinct projects. Ferox integrates Scud as its default package engine and Glint as its default desktop customization platform. Glint remains independently usable on other Linux distributions, Windows and macOS; it adapts to supported desktop environments and compositors rather than replacing them by force.

## 2. Complete profile ecosystem

### 2.1 Catalog overview

| Category | Profiles |
| --- | ---: |
| Software development | 12 |
| Cybersecurity | 15 |
| Artificial intelligence and research | 11 |
| Infrastructure and networking | 10 |
| Creative and gaming | 11 |
| General-purpose and productivity | 8 |
| **Total** | **67** |

The official catalog contains 67 proposed profiles, with unlimited additional community-created profiles. These are capability targets, not a claim that the listed tools are already integrated, tested or redistributable. The original draft's reference to 64 profiles was a counting error; the catalog itself is preserved in full.

### 2.2 Software development (12)

| Profile | Included capabilities |
| --- | --- |
| Full-stack | Node.js, Bun, Deno, databases, web frameworks |
| Systems programming | Rust, C, C++, Zig, assembly |
| Backend development | Go, Java, .NET, Python |
| Mobile development | Android SDK, Flutter, React Native |
| Desktop development | Tauri, Electron, Qt, GTK |
| Embedded systems | ESP-IDF, Arduino, STM32, PlatformIO |
| Kernel development | Kernel compilation, debugging, DKMS |
| Compiler engineering | LLVM, GCC, MLIR |
| WebAssembly | Emscripten, Wasmtime, WASI |
| Database engineering | PostgreSQL, MySQL, Redis, MongoDB |
| Distributed systems | gRPC, Kafka, messaging systems |
| Blockchain development | Solidity, Foundry, Rust toolchains |

### 2.3 Cybersecurity (15)

| Profile | Included capabilities |
| --- | --- |
| Penetration testing | Authorized security testing tools |
| CTF | Challenge-solving environments |
| Reverse engineering | Ghidra, radare2, binary analysis |
| Digital forensics | Volatility, Autopsy, disk analysis |
| Malware analysis | Disposable, isolated virtual machines |
| Network security | Wireshark, network auditing |
| Wireless security | Wireless testing and chipset management |
| Application security | SAST, DAST, dependency auditing |
| Cloud security | Infrastructure and configuration auditing |
| OSINT | Open-source intelligence tools |
| Cryptography | Cryptographic research and analysis |
| Hardware security | Firmware analysis and hardware debugging |
| Blue team | SIEM, monitoring, incident response |
| Red team | Authorized adversary simulation labs |
| Privacy | Tor, encryption, compartmentalization |

### 2.4 Artificial intelligence and research (11)

| Profile | Included capabilities |
| --- | --- |
| Machine learning | PyTorch, TensorFlow, scikit-learn |
| Deep learning | CUDA, ROCm, GPU acceleration |
| Local AI | llama.cpp, Ollama, local model management |
| Agentic AI | Agent runtimes and development tools |
| Data science | Jupyter, Pandas, Polars |
| Computer vision | OpenCV, image processing |
| Robotics | ROS, simulation environments |
| Scientific computing | Julia, R, SciPy |
| Mathematical research | SageMath, Octave |
| High-performance computing | MPI, OpenMP, GPU computing |
| Quantum computing | Qiskit, Cirq |

### 2.5 Infrastructure and networking (10)

| Profile | Included capabilities |
| --- | --- |
| DevOps | Terraform, Ansible, CI/CD |
| Cloud engineering | AWS, Azure, Google Cloud tools |
| Kubernetes | kubectl, Helm, local clusters |
| Server administration | SSH, web servers, monitoring |
| Virtualization | QEMU, KVM, libvirt |
| Container engineering | Docker, Podman, OCI |
| Network engineering | VLANs, routing, network simulation |
| Homelab | Self-hosting, NAS, local services |
| Site reliability | Observability, tracing, metrics |
| Edge computing | Lightweight distributed runtimes |

### 2.6 Creative and gaming (11)

| Profile | Included capabilities |
| --- | --- |
| Gaming | Steam, Proton, Wine, Lutris |
| Game development | Unity, Godot, Unreal Engine support |
| Graphics programming | Vulkan, OpenGL, WebGPU |
| 3D modeling | Blender, CAD tools |
| Animation | 2D and 3D animation |
| Video production | DaVinci Resolve support, Kdenlive, FFmpeg |
| Audio production | Ardour, JACK, PipeWire |
| Graphic design | GIMP, Krita, Inkscape |
| UI/UX design | Prototyping and design tools |
| Streaming | OBS Studio |
| Architecture and CAD | FreeCAD, engineering tools |

### 2.7 General-purpose and productivity (8)

| Profile | Included capabilities |
| --- | --- |
| Everyday desktop | Browsers, media, essential utilities |
| Office | Documents, spreadsheets, presentations |
| Student | Note-taking, academic tools, LaTeX |
| Research | Zotero, publishing, scientific tools |
| Minimalist | Bare essentials, terminal-first |
| Accessibility | Screen readers, assistive technologies |
| Portable | Live USB, encrypted persistent storage |
| Enterprise | VPN, authentication, management policies |

## 3. Profiles as a first-class system feature

A profile is an optional, versioned, declarative convenience pack describing a working capability or workflow. It is not an operating mode, a separate distribution, a compulsory package ownership category or a container by itself. Profiles should be inspectable, installable, composable, upgradable, exportable, importable and removable. Ferox should use one generic profile engine and data-driven manifests for all 67 profiles, rather than building 67 separate subsystems. After bootstrapping a setup, the user can ignore profiles entirely and manage software directly with Scud.

Install native host-compatible software natively by default. Use isolated distribution userlands for incompatible foreign package dependencies, language-specific environments for conflicting runtimes, and dedicated VMs for higher-risk workloads such as malware analysis. Do not create a container for each profile or each application by default. Databases and services may be native or containerized according to the user and workload.

A profile may propose configuration, services, IDE extensions and desktop integration, but must not silently overwrite personal configuration, force a specific editor or desktop, or automatically enable all services. Preview system changes and obtain explicit consent for activation, privilege changes and conflicting global settings. These optional capabilities do not constrain manual administration.

Each profile can define:

| Manifest area | Responsibility |
| --- | --- |
| Packages | Packages from multiple distribution repositories, requested through Scud |
| System configurations | Managed configuration settings and required defaults |
| Environment variables | Scoped environment configuration |
| SDKs and language runtimes | Versioned development toolchains |
| Kernel requirements | Necessary kernel capabilities, headers or compatible variants |
| Background services | Required or optional system and user services |
| Hardware requirements | GPU, CPU, network, device or other hardware capabilities |
| Security policies | Permissions, isolation requirements and hardening preferences |
| Desktop applications | Launchable GUI applications and desktop integration |
| IDE extensions | Optional editor integrations |
| Project templates | Reusable starter projects and workflow templates |
| Performance optimizations | Workload-aware tuning preferences |
| Isolated workspaces | Separate filesystem, runtime, service or security environments |

### 3.1 Example profile manifest

The following example is retained from the original proposal. The schema, package versions and CLI are illustrative, not a finalized interface.

```toml
[profile]
name = "game-development"
version = "1.0.0"

[packages.arch]
install = ["blender", "godot", "vulkan-tools"]

[packages.aur]
install = ["unityhub"]

[runtimes]
rust = "stable"
dotnet = "latest"

[hardware]
gpu_acceleration = true

[services]
docker = true # request installation/availability; startup requires separate consent

[optimizations]
performance_profile = "gaming"
```

A resolved installation should record concrete package/runtime versions and sources even when a manifest uses a moving selector such as `stable` or `latest`. Hardware flags and service requirements are evaluated before activation; the manifest cannot grant privileges or force a conflicting host-wide policy silently.

## 4. Composable profiles and the installation experience

### 4.1 One base ISO

Ship one minimal base ISO, with an installer allowing users to choose any combination of profiles, including an **Everything** option. The minimal base remains usable by itself. No dedicated Cyber, AI, Gaming or Enterprise edition is needed merely to choose a different toolset.

| Installer profile group | Available | Example selection (Everything) |
| --- | ---: | ---: |
| Software development | 12 | 12 |
| Cybersecurity | 15 | 15 |
| AI and research | 11 | 11 |
| Infrastructure and networking | 10 | 10 |
| Creative and gaming | 11 | 11 |
| General-purpose and productivity | 8 | 8 |
| **Selected** | **67** | **67 / 67** |

The installer and system profile manager should allow users to select or deselect individual profiles or whole groups, select everything, review the dependency and configuration plan, and copy or export the equivalent installation command or configuration.

### 4.2 Composition rules

- Deduplicate shared dependencies where their versions, ABI and ecosystem context are compatible. Do not merge packages solely because their names match.
- Permit ordinary Scud installs and removals outside profiles; track explicit installs independently of profile requirements. Profiles must not monopolize package management.
- Prefer native packages where safe; isolate only where compatibility, reproducibility or security requires it.
- Delegate ecosystem-specific dependency resolution to Scud and preserve isolated environments when versions or libraries cannot be shared.
- Resolve conflicts before committing an installation. Ask users to choose between incompatible host-wide settings instead of silently overwriting their configuration.
- Track profile ownership of packages, environments, managed configuration and services. Removing one profile must not break another profile or remove packages explicitly installed by the user.
- Keep installation, activation and service startup separate. All profiles can be installed without running all of their workloads simultaneously.
- Verify hardware availability, software licenses, repository availability, disk capacity and security restrictions. Report unsupported or unavailable components clearly.
- Use stronger VM isolation for untrusted malware analysis instead of treating shared-kernel compatibility containers as equivalent to dedicated security VMs.
- Coordinate rollback and recovery with system and package transactions. Preserve user data and clearly communicate what a rollback restores.

### 4.3 Conceptual installation flow

```mermaid
flowchart TD
    A[Install minimal Ferox base] --> B[Select any combination of profiles]
    B --> C[Resolve manifests and package sources]
    C --> D[Deduplicate compatible dependencies]
    D --> E{Host settings or dependencies conflict?}
    E -->|Yes| F[Isolate dependencies or resolve host choices]
    F --> G[Review hardware, licenses and installation plan]
    E -->|No| G
    G --> H[Create recovery checkpoint]
    H --> I[Apply package and configuration transactions]
    I --> J[Activate selected capabilities]
    J --> K[Record ownership and resolved state]
```

## 5. Community profile registry

Ferox should have a community-maintained profile registry inspired by the Arch User Repository (AUR). It must also support independent distribution, so users are not required to publish profiles to a central registry.

| Source | Intended support |
| --- | --- |
| Official registry | Maintained and tested Ferox profiles |
| Community registry | User-authored profiles |
| Git repository | Install profiles directly from independently hosted repositories |
| Local file | Import/install a local Ferox profile `.zip` archive or manifest |
| Exported configuration | Reproduce an existing profile selection on another compatible system |

The registry should provide discoverability, versioning, provenance and transparent trust levels. Community packages and profiles must not be treated as automatically trusted merely because they are listed in a registry.

### 5.1 Profile management CLI (concept)

These commands preserve the original proposed interface. The final Ferox system CLI name and command structure are not yet locked; `scud` is the confirmed package engine name.

```bash
os profile search
os profile install --all
os profile install cyber
os profile install community/embedded-pro
os profile create
os profile publish
os profile export --all --output workstation.zip
os profile import ./workstation.zip
os profile remove
```

Scud is responsible for the package operations requested by Ferox profiles. Ferox is responsible for system-level profile composition and configuration policy. The final integration may expose one unified entry point without merging the two project responsibilities.

### 5.2 Portable profile ZIP export and import (agreed requirement)

Ferox must support exporting profiles as ordinary `.zip` files and importing those files directly, including through the CLI and graphical profile manager or installer. A user can share a profile with another person, move a setup to another machine, or restore a selected set of profiles without publishing to the official/community registry or creating an account. Export a single profile, multiple selected profiles, or all installed profiles. Import should support inspection before application, conflict resolution, and cancellation.

Proposed CLI (names and flags illustrative):

```bash
ferox profile export fullstack --output fullstack.zip
ferox profile export fullstack systems ctf ai --output dev-workstation.zip
ferox profile export --all --output workstation.zip
ferox profile import ./workstation.zip --dry-run
ferox profile import ./workstation.zip
```

Proposed archive structure (versioned schema; exact names and serialization remain open):

```text
workstation.zip
├── manifest.toml
├── profiles/
│   ├── fullstack.toml
│   ├── systems.toml
│   └── ai.toml
├── locks/
│   └── packages.lock
├── config/             # optional, explicitly selected managed settings
├── assets/             # optional, redistributable profile assets
└── checksums.sha256
```

| Export/import concern | Required behavior |
| --- | --- |
| Scope | Single, selected or all profiles; include versions, package sources and dependencies needed to reproduce the selected profile definitions |
| Reproducibility | Record resolved versions and compatibility requirements where possible; report unavailable packages or differences rather than silently substituting |
| Configuration | Export only selected, managed, portable settings; preview merges and preserve existing personal settings by default |
| Privacy | Exclude credentials, API tokens, SSH private keys, personal files, database contents and machine-bound secrets by default; redact sensitive environment values |
| Trust | Validate archive paths, size limits, schema, checksums and provenance before extraction or applying changes; do not automatically execute imported scripts or grant privileges |
| Compatibility | Check Ferox/Scud versions, architecture, GPU, hardware, host settings and package availability; report unresolved incompatibilities |
| Offline use | Manifest-only archives may still need repositories; an optional offline bundle can include legally redistributable artifacts, with integrity checks |
| Ownership and rollback | Use the same profile planner and Scud transaction system as registry installs; track ownership, preserve user data and provide a recovery checkpoint |

ZIP portability is a product requirement, not an assertion that a profile archive is a full disk image or that all hardware-specific settings can be reproduced on every machine. A full OS backup is a separate concern. The archive layout, CLI flags, signing model and offline bundle format above are proposed implementation choices.

## 6. Overall OS architecture

### 6.1 Three independent projects

| Project | Purpose | Integration |
| --- | --- | --- |
| [Ferox](https://github.com/Astraive/Ferox) | Universal Linux OS, installer, profiles, system management, recovery and deployment | Integrates Scud and Glint |
| [Scud](https://github.com/Astraive/Scud) | Universal multi-distribution package engine, adapters, dependency environments and package lifecycle | Default Ferox package engine; standalone use on other Linux distributions is proposed |
| [Glint](https://github.com/Astraive/Glint) | Cross-platform desktop customization, programmable UI, widgets, animations, themes and platform adapters | Default Ferox desktop integration; independently supports Windows, macOS and other Linux distributions |

All three projects retain their independent identity, repositories and release lifecycles. Glint is not Ferox-exclusive. On Linux it targets Wayland and X11 and desktop-specific adapters for GNOME, KDE Plasma, Hyprland, Sway and other environments, with capability detection and graceful fallback. Ferox should not require Glint on headless servers or prevent use of other desktop environments. The existing `glint-library` theme registry remains an independent part of the Glint ecosystem.

### 6.2 Conceptual system layers

```mermaid
flowchart TB
    U[Users and administrators] --> UI[Desktop experience / CLI / management interfaces]
    UI --> G[Glint - optional desktop integration]
    UI --> P[Ferox profile engine]
    UI --> M[Ferox system management]
    P --> M
    P --> S[Scud universal package engine]
    M --> S
    S --> A[Arch / AUR / BlackArch]
    S --> D[Debian / Ubuntu / Kali]
    S --> F[Fedora / RPM / COPR]
    S --> O[Nix / Alpine / other ecosystems]
    S --> X[Flatpak / AppImage / source]
    A --> R[Native or isolated userlands]
    D --> R
    F --> R
    O --> R
    X --> R
    R --> K[Linux host and kernel]
    M --> K
    G --> K
```

### 6.3 System responsibilities

| Layer | Responsibility |
| --- | --- |
| Desktop and user experience | Optional Glint integration, existing desktop environments and compositors, CLI and management surfaces |
| Profile engine | Profile definitions, composition, dependency requests, configuration and ownership |
| System management engine | Updates, snapshots, recovery, hardware, drivers, kernels and configuration |
| Scud universal package engine | Repository discovery, native adapters, package resolution, provenance and lifecycle |
| Ecosystem environments | Isolated package libraries, runtime compatibility and application integration |
| System runtime | Namespaces, OCI containers, virtualization, service management and security boundaries |
| Linux host and kernel | Kernel, storage, networking, boot, device drivers and system services |

Multiple package ecosystems must not independently overwrite the same host root or share incompatible system libraries. Foreign applications and toolchains can run in isolated distribution userlands and be exported into the host workflow. Kernel modules, drivers and host-critical system packages require explicit host compatibility and policy.

An Arch-derived host, Rust orchestration, systemd, Btrfs snapshots, OCI environments and KVM are previously proposed implementation directions, not finalized choices or current implementation claims. One is decided since: the first image is based on Arch Linux ([input policy](../architecture/image-input-policy.md)).

## 7. Non-negotiable design principles

| Principle | Decision |
| --- | --- |
| Open source | Core OS and management engines are open source |
| Root access | Unrestricted administrative control; no artificial lockouts |
| Bloat | Nothing unnecessary installed by default |
| Profiles | All 67 profiles available and composable; simultaneous installation with explicit constraint resolution; entirely optional for daily use |
| Profile portability | Export and import single or multiple profiles as `.zip` archives, locally and without a mandatory registry |
| Native-first | Native host-compatible software by default; isolate incompatible dependencies or higher-risk workloads as needed |
| User choice | No mandatory editor, desktop, container per profile, service activation or silent personal configuration changes |
| Package freedom | Multiple Linux ecosystems supported through Scud |
| Customization | No locked desktop or workflow; Glint default but not mandatory |
| Reliability | Recovery and coordinated rollback |
| Privacy | No mandatory telemetry or account |
| Offline usage | Fully supported for local capabilities and available offline repositories/artifacts |
| Security | Isolation and configurable hardening |
| Performance | Minimal runtime overhead |
| Vendor lock-in | None |
| Community | Custom packages, profiles and repositories |

The principles are requirements and design targets. They should guide engineering decisions and be tested rather than asserted as already-delivered features.

## 8. Deployment, reliability and compatibility

Ferox should be designed for the complete profile vision from the beginning while allowing incremental implementation. Supporting every workload must not mean enabling every background service or installing every SDK by default.

| Deployment | Expected capabilities |
| --- | --- |
| Minimal / terminal-first | Small base, manual control, optional profile installation |
| Daily-driver desktop and laptop | Reliable networking, graphics, audio, power management and optional Glint desktop customization |
| Engineering workstation | Reproducible SDKs, project environments, containers, virtual machines, AI and security tooling |
| GPU compute and research | Hardware-aware GPU runtimes, scientific computing, local AI and HPC profiles |
| Headless server and cloud | No required desktop, unattended provisioning, service management, networking and storage |
| Enterprise infrastructure | Staged updates, private repositories, auditing, identity, fleet management, recovery and eventual supported release policies |
| Portable environment | Live USB and optional encrypted persistence |

Server compatibility is a core design requirement. Enterprise-grade availability, lifecycle guarantees, certifications and long-term security maintenance are future operational commitments that require verification and staffing. A rolling developer workstation and a production server may need different tested update policies; that should not require separate profile-specific distributions.

### 8.1 Product engineering priorities

| Priority | Capability |
| ---: | --- |
| 1 | Scud universal package management |
| 2 | Arch-level freedom and customization |
| 3 | Reliable updates and recovery |
| 4 | Hardware and driver compatibility |
| 5 | Performance and low overhead |
| 6 | Native developer experience |
| 7 | Multi-distribution environments |
| 8 | Workstation and server compatibility |
| 9 | Optional composable profiles and ZIP portability |
| 10 | Optional declarative configuration |
| 11 | Glint desktop integration |
| 12 | Community profile registry |

This is the agreed product direction, not a fixed implementation schedule. Retain all 67 profiles in the long-term scope and implement them incrementally using the same generic engine. Profiles should save setup time and improve portability without making normal Linux usage more complex.

## 9. Decisions and scope boundaries

| Status | Item |
| --- | --- |
| Agreed | Ferox name; `scud` package engine; Glint default desktop customization and independent cross-platform support |
| Agreed | All six categories and all 67 profiles; one minimal base and an Everything installation option |
| Agreed | Profiles are optional convenience packs, never mandatory; one generic engine, native-first installation, isolation as needed, manual package management retained |
| Agreed | No forced IDE/desktop, automatic activation of every service or silent personal configuration overwrite |
| Agreed | Profile export and import using portable `.zip` archives, including selected or all profiles |
| Agreed | Full control, optional declarative configuration, package freedom, isolation, recovery, offline use and community extensions |
| Agreed | Desktop/workstation and server/enterprise scope; no mandatory GUI on server |
| Decided for the first image | Arch Linux as the base, from the package snapshot of 15 December 2026 ([input policy](../architecture/image-input-policy.md)) |
| Proposed | Rust system orchestration, Btrfs, OCI and systemd |
| Proposed | Scud independently installable on other Linux distributions; final CLI/API, profile manifest schema and ZIP archive layout |
| Open | Exact release channels, host compatibility matrix, supported hardware, license compliance, security policy, project name/trademark availability, and maintenance model |

### Related project documents

- [Ferox project](https://github.com/Astraive/Ferox)
- [Ferox profile catalog](../profiles/profile-catalog.md)
- [Ferox–Scud–Glint ecosystem architecture](../architecture/ecosystem-architecture.md)
- [Scud project](https://github.com/Astraive/Scud)
- [Glint project](https://github.com/Astraive/Glint)

---

**Ferox — One OS. Every ecosystem. Every workflow. Full control.**
