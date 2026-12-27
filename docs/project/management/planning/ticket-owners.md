# Who is accountable for which ticket

Each ticket of Ferox belongs to one Rust crate or to one part of the repository that is not written in Rust ([CORE-010](https://github.com/Astraive/Ferox/issues/386)). The tickets say it themselves, in the lines "Primary Rust crate" and "Component". These tables sum up the 951 tickets that existed on 27 December 2026, open and closed. The ticket decides when they differ later.

The older tickets of F0 to F2 have no such line. They are counted by their IDs: `OSB`, `BLD`, `SYS`, `IMG`, `VER`, `BRG` and `DOCX` with the image scripts, and epics, `FND`, `FQA` and the roadmap with the coordination.

An accountable crate does not make a ticket Rust work. Many of them only collect evidence, and their line "Work mode" says so. A phase is accepted by outcomes that were run and tested on their own, never by the list of active crates.

## Rust crates

What each crate is for is in [the workspace](../../../architecture/rust-workspace.md).

| Crate | Tickets | Numbers |
| --- | --- | --- |
| `ferox-core` | 34 | 314, 316, 318–320, 322–325, 328–330, 332–335, 348, 349, 353–355, 359, 377–381, 383, 386, 387, 389, 391, 439, 440 |
| `ferox-api` | 3 | 388, 403, 406 |
| `ferox-cli` | 1 | 385 |
| `ferox-security` | 1 | 382 |
| `ferox-daemon` | 2 | 384, 390 |
| `ferox-config` | 7 | 370–376 |
| `ferox-recovery` | 9 | 971–979 |
| `ferox-scud` | 25 | 313, 315, 317, 321, 326, 327, 331, 336, 346, 347, 350–352, 356–358, 360–368 |
| `ferox-updates` | 119 | 407, 809–817, 819–827, 829–837, 839–847, 849–857, 859–867, 869–876, 879–887, 889–896, 911–919, 921–927, 931–939, 951–957, 961–967 |
| `ferox-installer` | 44 | 405, 818, 828, 838, 848, 858, 868, 877, 878, 888, 897, 898, 920, 928–930, 940–950, 958–960, 968–970, 980–990 |
| `ferox-network` | 11 | 458, 491–494, 1012–1017 |
| `ferox-profiles` | 10 | 337–345, 369 |
| `ferox-portability` | 0 | None yet. The gates 443 to 446 name it, and so do 376, 406. |
| `ferox-services` | 13 | 401, 402, 404, 408–417 |
| `ferox-hardware` | 48 | 418–437, 453–457, 459–462, 464–473, 1003–1011 |
| `ferox-fleet` | 32 | 392–399, 495–502, 991–1002, 1018–1021 |

## Everything else

| Component | Where | Tickets | Numbers |
| --- | --- | --- | --- |
| Installer and recovery scripts | `image/profile/airootfs/usr/local/bin/`, `tests/installer/`, `tests/recovery/` | 207 | 310–312, 438, 442, 475–490, 623–808 |
| Image, boot and virtual machine scripts | `image/`, `scripts/`, `tests/boot/`, `tests/image/`, `tests/toolchain/` | 363 | 10–31, 33–106, 108–148, 151–161, 163–177, 179, 180, 182–259, 503–622 |
| Qualification across components | `docs/`, `tests/` | 6 | 447–452 |
| Roadmap, decisions, epics and gates | `docs/project/management/` | 13 | 3–8, 32, 107, 443–446, 474 |
| Image inputs and kernel packages | `image/inputs.lock.json`, `image/kernel/` | 1 | 463 |
| Reconciliation of the backlog | `docs/project/management/` | 1 | 441 |
| Optional desktop in the image | `image/profile/` | 1 | 400 |
