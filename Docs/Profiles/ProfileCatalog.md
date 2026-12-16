# Official profile catalog

> Planning baseline. Proposed components, workflows, and command examples are not statements of delivered functionality.

All 67 profiles are composable on one minimal Ferox base. Profiles define package requests, runtimes, services, configuration, hardware requirements, workspaces and security/performance preferences. Installation must deduplicate dependencies and report conflicts rather than silently overwrite host-wide settings. Profiles remain optional convenience packs; normal Scud package management is independent of profiles. One generic engine manages all profiles, using native software where compatible and isolated environments only when needed. Never force IDEs, desktops, service activation or silent personal configuration changes.

## Software development (12)

- Full-stack

- Systems programming

- Backend development

- Mobile development

- Desktop development

- Embedded systems

- Kernel development

- Compiler engineering

- WebAssembly

- Database engineering

- Distributed systems

- Blockchain development

## Cybersecurity (15)

- Penetration testing

- CTF

- Reverse engineering

- Digital forensics

- Malware analysis

- Network security

- Wireless security

- Application security

- Cloud security

- OSINT

- Cryptography

- Hardware security

- Blue team

- Red team

- Privacy

## Artificial intelligence and research (11)

- Machine learning

- Deep learning

- Local AI

- Agentic AI

- Data science

- Computer vision

- Robotics

- Scientific computing

- Mathematical research

- High-performance computing

- Quantum computing

## Infrastructure and networking (10)

- DevOps

- Cloud engineering

- Kubernetes

- Server administration

- Virtualization

- Container engineering

- Network engineering

- Homelab

- Site reliability

- Edge computing

## Creative and gaming (11)

- Gaming

- Game development

- Graphics programming

- 3D modeling

- Animation

- Video production

- Audio production

- Graphic design

- UI/UX design

- Streaming

- Architecture and CAD

## General-purpose and productivity (8)

- Everyday desktop

- Office

- Student

- Research

- Minimalist

- Accessibility

- Portable

- Enterprise

## Composition rules

- Each profile has a versioned manifest and lockable resolved package/environment plan.

- Shared dependencies are reference-counted; removing one profile must not break another.

- Conflicting host-wide choices (kernel, security policy, service ports, desktop session defaults) require resolution. Installing all profiles means making the capabilities available, not enabling incompatible settings at once.

- Risky security research environments use appropriate isolation; malware analysis belongs in disposable VMs rather than shared-home containers.

- Hardware, licenses and proprietary software availability are evaluated explicitly.

- Community profiles can come from a registry, Git repository or local package. Ferox must support exporting and importing single, selected or all profiles as portable .zip archives, with a preview and validation before applying them.
