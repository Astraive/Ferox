# The Rust workspace

New management code of Ferox is written in Rust, in one Cargo workspace of at most 16 crates. This page says what each crate is for, which others it may use, and which contracts they share. The machine-readable form is [crates/inventory.json](../../crates/inventory.json), and [a check](#how-it-is-checked) compares the code with it.

**Where this comes from.** The project owner's ticket [CORE-010](https://github.com/Astraive/Ferox/issues/386) asks to "document the owner's approved Rust union of 16 Ferox crates", names the 16 crates and sets these rules: `ferox-core` uses no other crate, the API has no dependency on an implementation, the command line only calls the typed client, the daemon puts the others together, no circle, no empty crate, and no crate without an approved change. This page repeats that. The other choices on it were made while writing it, for the review of its pull request: the exact edges between the crates, the framing and the limits of the protocol, and the form of the records.

## The crates

| Crate | Builds | First phase | What it owns | May use |
| --- | --- | --- | --- | --- |
| `ferox-core` | library | F3 | Shared types: system status, plans, approvals, operation records and locks. No feature logic. | none |
| `ferox-api` | library | F3 | The versioned local protocol and its typed client. No authorization and no change of the system. | `core` |
| `ferox-cli` | program `feroxctl` | F3 | The command line. Asks through the typed client and prints. | `api`, `core` |
| `ferox-security` | library | F3 | Which local caller may do which operation, and what a diagnosis may show. | `api`, `core` |
| `ferox-daemon` | program `feroxd` | F3 | The privileged service: authenticates callers and composes the other crates. | every crate but `cli` |
| `ferox-config` | library | F3 | Declared host configuration: its schema, layers, preview and history. | `core` |
| `ferox-recovery` | library, program `ferox-rescue` | F3 | Checkpoints of the host, and going back to them. | `core` |
| `ferox-scud` | library | F3 | The typed connection to Scud. Scud keeps its solver, adapters and receipts. | `core` |
| `ferox-updates` | library | F3 | Staging, trial, confirmation and withdrawal of a host update. | `config`, `core`, `recovery`, `scud`, `services` |
| `ferox-installer` | library, program `ferox-plan` | F3 | The typed plan and progress around the existing installer. | `config`, `core`, `hardware`, `profiles`, `recovery`, `scud` |
| `ferox-network` | library | F3 | Network settings through NetworkManager, with a way back when the connection is lost. | `config`, `core`, `recovery` |
| `ferox-profiles` | library | F4 | The one engine for all optional profiles. | `config`, `core`, `hardware`, `scud`, `services` |
| `ferox-portability` | library | F4 | Local archives of profiles: export, preview and import. | `config`, `core`, `profiles` |
| `ferox-services` | library | F3 | System services and the optional desktop session, through systemd. | `config`, `core` |
| `ferox-hardware` | library | F5 | What the computer has, and what Ferox can say about it. | `core` |
| `ferox-fleet` | library | F5 | Unattended setup of computers, and their reports and diagnostics. | `api`, `config`, `core`, `installer`, `network`, `security`, `updates` |

Each is at `crates/` and its name. The names in the last column are without `ferox-`. The first phase is the earliest [milestone](../project/management/planning/milestones.md) of the tickets that name the crate. `ferox-services` has F3 because the gate of F3 asks for its service lifecycle, and `ferox-portability` has F4 because that gate asks for its archives. [Every ticket has one accountable crate or component](../project/management/planning/ticket-owners.md).

`ferox-core` and `ferox-cli` exist today. A crate joins the workspace with its first working code and its tests, and until then it is absent. That all 16 are there is a separate question for F6 ([CORE-015](https://github.com/Astraive/Ferox/issues/391)).

`ferox-plan` shows and checks the plan of an installation, and `ferox-rescue` finds and shows installed systems. Both work without the daemon, because the live medium and a damaged system have none. A library may join before its program.

An edge in the table may be used and need not be. A new edge or crate changes the inventory and this page in a pull request of its own, with the reason.

## What stays as it is

- The image build, the installer, the restore and the boot tools are Bash and Python, have been tested in virtual machines, and stay. `ferox-installer` and `ferox-recovery` call or wrap them. Nothing is rewritten only to be in Rust.
- `ferox-status`, `ferox-install` and `ferox-restore` keep working without any Rust program. A system without `feroxctl`, `feroxd`, Scud or Glint can still be started, repaired and managed with its own tools.
- Scud resolves and applies packages, and keeps its adapters and receipts. `ferox-scud` only speaks to it. Who approves and who recovers is in the [package boundary](host-package-transaction-boundary.md), which this page does not change.
- Glint owns what is inside the desktop. No crate depends on it.

## feroxctl

`feroxctl status` says what a system is made of: kernel, image, firmware, storage, and the versions of the optional parts. It needs no privilege and no daemon, writes nothing and uses no network.

```text
kernel    7.3.8-arch1-1 on x86_64
image     Ferox Linux (prototype) 0.1.0-alpha.1, live from build aae7757293c8fb99…
firmware  UEFI, Secure Boot unavailable: this firmware does not have it
storage   overlay on airootfs at /, 252 of 256 MiB available
scud      unavailable: the command `scud` is not on this system
glint     unavailable: the command `glint` is not on this system
```

Each part is a `Fact` with one of three states. **Known** has a value. **Unavailable** means that the system certainly does not have it. **Unknown** has a reason, and is never to be read as "no": in a container, for example, nobody can say which firmware started the computer. An empty text is unknown too, never a value. An optional part gets five seconds to answer, as with `ferox-status`, and is stopped after that. What it started and left running is stopped with it. With `--json` the answer is one document.

The exit status is 0 when a status was printed, whatever it says, 1 when it could not be written, and 2 for a wrong command line.

## Documents and their versions

What leaves a process as JSON is a `Document` of `ferox-core`: an object with `kind`, such as `ferox-status`, and `schemaVersion`, a whole number. Fields are in camelCase, as the [naming conventions](../standards/naming-conventions.md) say. A reader takes exactly the version that it knows and refuses every other, so each change of fields or meaning raises the number.

Text that another program wrote, such as an error message, goes through `Redacted` before it is shown, sent or stored. That hides values after names like `token=`, credentials in web addresses, private keys, and the owner of a home directory. It also takes out characters that show nothing, such as those that turn the direction of the text. It is a net, and no reason to pass on a secret.

## The local protocol

For [CORE-012](https://github.com/Astraive/Ferox/issues/388) and [CORE-014](https://github.com/Astraive/Ferox/issues/390).

- **Local only.** One connection is a Unix socket below `/run/ferox/`. There is no network listener, and no part of Ferox needs one.
- **Typed.** A request names one operation of a closed list, with parameters of its own type. There is no operation that runs a command line, and none that takes a path to act on. Who the caller is comes from the socket, never from the message.
- **Framed and limited.** A message is its length in four bytes, most significant first, and then that much JSON. More than 1 MiB is refused before it is read.
- **Versioned.** Each message has the protocol's `major` and `minor`. A different major version is refused with an error that names the supported one. Within a major version a server may add operations and fields of answers. A client ignores an unknown field of an answer, but a server refuses one of a request, because it could be a limit that it does not know.
- **Without the daemon.** Whatever only reads, `feroxctl` can also answer in its own process, through the same types.

| The client speaks | The server speaks | Result |
| --- | --- | --- |
| 1.0 | 1.0 | Works. |
| 1.0 | 1.3 | Works. The client ignores fields that came later. |
| 1.3 | 1.0 | Works for what 1.0 has. A later operation gets `unknownOperation`. |
| 2.0 | 1.0 | Refused with `unsupportedProtocol` and `1.0`. Nothing else of the message is looked at. |

## Operations and their records

For [CORE-003](https://github.com/Astraive/Ferox/issues/379), [CORE-004](https://github.com/Astraive/Ferox/issues/380), [CORE-005](https://github.com/Astraive/Ferox/issues/381) and [CORE-011](https://github.com/Astraive/Ferox/issues/387).

- An operation gets its ID when it is approved. The ID is never used again, whatever happens to the operation.
- Before the approval, a plan is only in memory. A preview, or a plan that is dropped, writes nothing.
- The records are at `/var/lib/ferox/operations/`, one file for each operation. A file is written beside its place, flushed and renamed, so that a reader finds the old or the new one.
- A record that is damaged, or has a schema version that the program does not know, stops new changes and is left as it is. Reading everything else goes on.
- A later version may bring a migration. It keeps the original file, the IDs and the fingerprints. An older program refuses a newer record, and never writes it back.

## How it is checked

[scripts/check-workspace.py](../../scripts/check-workspace.py) asks `cargo metadata --no-deps` for the members and compares them with the inventory: name, path, build targets and use of each other, also for tests and build scripts. It refuses a member without code or without a test, a directory without a member, a circle, a crate that is neither from this workspace nor from crates.io (also in `Cargo.lock`, so also one that another crate uses), a `[patch]` or `[replace]` table, a toolchain without an exact version, and a missing `Cargo.lock`. [Its tests](../../scripts/test-check-workspace.py) change copies of the real workspace in each of these ways.

[The workflow](../../.github/workflows/check-workspace.yml) runs that, formatting, Clippy and the tests. It also builds the image, starts it on BIOS and UEFI, and compares `feroxctl status` with what `uname`, `findmnt`, `stat` and the firmware's variables say there. The program is on a second disk in that test, because the image does not have it yet ([CORE-008](https://github.com/Astraive/Ferox/issues/384)). No physical computer was used.

The toolchain is pinned in `rust-toolchain.toml`, and `Cargo.lock` is part of the repository. Unsafe code is forbidden in every crate.
