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

`ferox-core`, `ferox-api` and `ferox-cli` exist today. A crate joins the workspace with its first working code and its tests, and until then it is absent. That all 16 are there is a separate question for F6 ([CORE-015](https://github.com/Astraive/Ferox/issues/391)).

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

`ferox-api` has the messages, the typed `Client`, and the `Service` that whoever answers implements. It opens no socket and decides nothing about who may ask: that is for the daemon ([CORE-014](https://github.com/Astraive/Ferox/issues/390)) and `ferox-security`.

- **Local only.** One connection is a Unix socket below `/run/ferox/`. There is no network listener, and no part of Ferox needs one.
- **Typed.** A request names one operation of a closed list, with parameters of its own type. There is no operation that runs a command line, and none that takes a path to act on. Who the caller is comes from the socket, never from the message.
- **Framed and limited.** A message is its length in four bytes, most significant first, and then that much JSON. More than 1 MiB is refused before it is read, and ends the connection.
- **Versioned.** Each message has the protocol's `major` and `minor`. A different major version is refused with an error that names the supported one. Within a major version a server may add operations and fields of answers. A client ignores an unknown field of an answer, but a server refuses one of a request, because it could be a limit that it does not know.
- **Without the daemon.** Whatever only reads, `feroxctl` answers in its own process, through the same client and the same messages.

Version 1.0 has three operations, and all of them only read: `hello` names the version and the operations of the server, `status` is the status, and `operationRecord` is the record of one operation by its ID.

```json
{"protocol": {"major": 1, "minor": 0}, "id": 7, "operation": "status", "parameters": {}}
{"protocol": {"major": 1, "minor": 0}, "id": 7, "answer": {"kernel": {}}}
{"protocol": {"major": 1, "minor": 0}, "id": 7, "error": {"code": "unknownOperation", "message": "there is no operation `run`"}}
```

| The client speaks | The server speaks | Result |
| --- | --- | --- |
| 1.0 | 1.0 | Works. |
| 1.0 | 1.3 | Works. The client ignores fields that came later. |
| 1.3 | 1.0 | Works for what 1.0 has. The client knows from `hello` what that is, and a later operation gets `unknownOperation`. |
| 2.0 | 1.0 | Refused with `unsupportedProtocol`, and the reply says `1.0`. Nothing else of the message is looked at. |

`protocol` and `id` are in every message of every major version, and `error` in every refusal. [The tests](../../crates/ferox-api/tests/protocol.rs) send each row over a socket or through the same function.

## Changing a system

Every crate that changes something does it through these types of `ferox-core`, whether it installs packages, writes configuration or restores a checkpoint.

| Step | Type | What holds |
| --- | --- | --- |
| Propose | `Proposal` | One root in one state (`Target`), who asked, the provider with the version of its contract, the policy revision, the exact source, every effect, and what is unknown or not covered. A request for two roots is two proposals. |
| Freeze | `Plan` | Nothing in it can change any more. Its fingerprint is the SHA-256 of all of it. It is only in memory. |
| Approve | `Approval` | One actor's yes to one fingerprint, for at most 24 hours and one use. It names the kinds of effects, so that a yes to a package is no yes to a restart. A plan with an unknown effect cannot be approved. The operation gets its ID here. |
| Begin | `Operations::begin` | See below. The answer is an `Operation`, which holds the root. |
| Work | `Operation::start` | Records the checkpoint, or that there is none. Only then does the provider begin. |
| Finish | `Applying::finish` | Takes the effects that a fresh look found. All of them and no other: committed. None: unchanged. Anything else: partial. A provider that says "done" counts for nothing. |

An `Effect` is one change of one thing: its kind, its name, and its state before and after. So the same form holds a package version, the digest of a file, a boot entry and a running service, and what was planned can be compared with what was seen.

A preview reads what is on the system already. When it needs newer package lists or a download, that is a proposal of its own, with its own approval.

`begin` does this, and nothing is written before the second step:

1. Check the approval by itself: the plan, the time, the scope.
2. Take the lock of the root at `/run/ferox/locks/`. Another operation of Ferox on this root ends here with "busy" when the caller's patience is over.
3. Wait until the locks of others are free, such as pacman's `db.lck` or a lock file of Scud. Ferox never takes, breaks or removes one. The provider takes its own when it begins, and fails by itself if someone was faster.
4. Read all records. One that was used for this approval, one that left this root uncertain, or one that cannot be read ends it.
5. Look at the system again and compare root, inventory, policy, source and provider with the approval.
6. Write the record.

An operation that is lost, with its process or by a forgotten end, leaves its lock free and its record open. **Its root is then frozen:** the next operation is refused and names the lost one. A partial result freezes it too. Nothing is continued or repeated by itself. Other roots and everything that only reads go on. How a person looks at a frozen root and releases it comes with [CORE-007](https://github.com/Astraive/Ferox/issues/383).

## Records

Each approved operation has one file at `/var/lib/ferox/operations/`, which only root can read. It has the plan, the approval, and each state with its time. The history only grows.

- A file is written beside its place, flushed, renamed, and its directory flushed. A process that is killed at any of these moments leaves the old record or the new one. A left `.tmp` file is ignored.
- The file holds a digest of its record. Damage is found also where the text still reads well.
- A record that is damaged, or has a schema version that the program does not know, stops new changes on every root, because nobody knows which one it was about. It is left as it is.
- A migration to a later version ([CORE-011](https://github.com/Astraive/Ferox/issues/387)) keeps the original file, the IDs and the fingerprints. An older program refuses a newer record and never writes it back.

The digest finds accidents, not an attacker: whoever can write as root can also make a new one. Without its directory of records, a system looks like one that never had an operation.

## How it is checked

[scripts/check-workspace.py](../../scripts/check-workspace.py) asks `cargo metadata --no-deps` for the members and compares them with the inventory: name, path, build targets and use of each other, also for tests and build scripts. It refuses a member without code or without a test, a directory without a member, a circle, a crate that is neither from this workspace nor from crates.io (also in `Cargo.lock`, so also one that another crate uses), a `[patch]` or `[replace]` table, a toolchain without an exact version, and a missing `Cargo.lock`. [Its tests](../../scripts/test-check-workspace.py) change copies of the real workspace in each of these ways.

The tests of operations use a made-up root and a made-up provider, in directories that they delete. They kill a real process at each step of a write, and race three processes for one root and kill the one that holds it. A killed process is not a power cut: that the disk keeps what was flushed is not tested. No package manager was run.

[The workflow](../../.github/workflows/check-workspace.yml) runs that, formatting, Clippy and the tests. It also builds the image, starts it on BIOS and UEFI, and compares `feroxctl status` with what `uname`, `findmnt`, `stat` and the firmware's variables say there. The program is on a second disk in that test, because the image does not have it yet ([CORE-008](https://github.com/Astraive/Ferox/issues/384)). No physical computer was used.

The toolchain is pinned in `rust-toolchain.toml`, and `Cargo.lock` is part of the repository. Unsafe code is forbidden in every crate.
