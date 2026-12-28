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

`ferox-core`, `ferox-api`, `ferox-security`, `ferox-daemon`, `ferox-cli`, `ferox-scud` and `ferox-updates` exist today. A crate joins the workspace with its first working code and its tests, and until then it is absent. That all 16 are there is a separate question for F6 ([CORE-015](https://github.com/Astraive/Ferox/issues/391)).

`ferox-plan` shows and checks the plan of an installation, and `ferox-rescue` finds and shows installed systems. Both work without the daemon, because the live medium and a damaged system have none. A library may join before its program.

An edge in the table may be used and need not be. A new edge or crate changes the inventory and this page in a pull request of its own, with the reason.

## What stays as it is

- The image build, the installer, the restore and the boot tools are Bash and Python, have been tested in virtual machines, and stay. `ferox-installer` and `ferox-recovery` call or wrap them. Nothing is rewritten only to be in Rust.
- `ferox-status`, `ferox-install` and `ferox-restore` keep working without any Rust program. A system without `feroxctl`, `feroxd`, Scud or Glint can still be started, repaired and managed with its own tools.
- Scud resolves and applies packages, and keeps its adapters and receipts. `ferox-scud` only speaks to it, and [another page](consumer-contract.md) says what it may use. Who approves and who recovers is in the [package boundary](host-package-transaction-boundary.md), which this page does not change.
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

Where `feroxd` runs, the same question goes to it. Everything else needs it:

| Command | Who | What it does |
| --- | --- | --- |
| `feroxctl status` | everybody | The status. Works without the daemon too. |
| `feroxctl preview --root ROOT --install NAME… --remove NAME…` | everybody | Shows the plan of a change of packages, with its fingerprint. Changes nothing. |
| `feroxctl plan FINGERPRINT` | who asked for it, and root | Shows a plan that waits for a yes. |
| `feroxctl approve FINGERPRINT --allow KIND…` | root | Says yes to exactly this plan and to these kinds of effects, and carries it out. Exit status 0 only if exactly the approved effects were found afterwards. |
| `feroxctl history` | everybody for the own operations, root for all | Lists operations, the newest first. |
| `feroxctl history OPERATION` | the same | Explains one: what was approved, what was found, why it failed, and what to do now. |
| `feroxctl reconcile OPERATION --note TEXT` | root | Says that a person has looked at the root of a lost or partial operation. Repairs nothing. |

Each takes `--json`.

**No provider for a real root exists yet.** So `preview` for `host` is refused today, and the only root that `feroxd` can change is a directory for tests, if whoever starts it names one with `--fixture`. Through `ferox-scud`, Ferox can [only ask Scud](consumer-contract.md) so far.

## Documents and their versions

What leaves a process as JSON is a `Document` of `ferox-core`: an object with `kind`, such as `ferox-status`, and `schemaVersion`, a whole number. Fields are in camelCase, as the [naming conventions](../standards/naming-conventions.md) say. A reader takes exactly the version that it knows and refuses every other, so each change of fields or meaning raises the number.

Every digest of JSON is the SHA-256 of one exact text, `canonical_json`: UTF-8 without spaces, names sorted by their bytes, and only `"`, `\` and control characters escaped. A number with a fraction has none. A document that holds a digest of itself, such as a plan or a record, has the digest of everything else in it, `kind` and `schemaVersion` included. So any tool can check a file without the code of Ferox:

```sh
python3 -c 'import hashlib, json, sys
record = json.load(open(sys.argv[1])); said = record.pop("digest")
text = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
print(said == "sha256:" + hashlib.sha256(text.encode()).hexdigest())' operation.json
```

Text that another program wrote, such as an error message, goes through `Redacted` before it is shown, sent or stored. That hides values after names like `token=`, credentials in web addresses, private keys, and the owner of a home directory. It also takes out characters that show nothing, such as those that turn the direction of the text. It is a net, and no reason to pass on a secret.

## The local protocol

`ferox-api` has the messages, the typed `Client`, and the `Service` that whoever answers implements. It opens no socket and decides nothing about who may ask: that is for [the daemon and `ferox-security`](#feroxd-and-its-callers).

- **Local only.** The daemon listens on the Unix socket `/run/ferox/feroxd.sock`. There is no network listener, and no part of Ferox needs one.
- **Typed.** A request names one operation of a closed list, with parameters of its own type. There is no operation that runs a command line, and none that takes a path to act on. Who the caller is comes from the socket, never from the message.
- **Framed and limited.** A message is its length in four bytes, most significant first, and then that much JSON. More than 1 MiB is refused before it is read, and ends the connection.
- **Versioned.** Each message has the protocol's `major` and `minor`. A different major version is refused with an error that names the supported one. Within a major version a server may add operations and fields of `hello`. A client ignores an unknown field of a reply, but a server refuses one of a request, because it could be a limit that it does not know.
- **Documents keep their own version.** The status and the record are sent as documents, with `kind` and `schemaVersion`. A client that does not know the version says which one it got, and that is no damaged reply. Its other operations go on.
- **Without the daemon.** `feroxctl` answers a status in its own process, through the same client and the same messages.

| Operation | Since | Parameters | Answer |
| --- | --- | --- | --- |
| `hello` | 1.0 | | The version and the operations of the server. |
| `status` | 1.0 | | `ferox-status` |
| `operationRecord` | 1.0 | `id` | The whole `ferox-operation`, or nothing. |
| `history` | 1.1 | `before`: an operation, or null | `ferox-history` with at most 100 entries. |
| `diagnosis` | 1.1 | `id` | `ferox-diagnosis`, or nothing. |
| `previewPackages` | 1.1 | `root`, `install`, `remove`: names | The `ferox-plan`, which then waits in the memory of the server. |
| `waitingPlan` | 1.1 | `fingerprint` | The `ferox-plan`, or nothing. |
| `approve` | 1.1 | `fingerprint`, `scope`: kinds of effects | `ferox-diagnosis`, when the operation has ended. |
| `reconcile` | 1.1 | `operation`, `note` | `ferox-diagnosis` |

An approval itself is never in a message. `approve` only names a plan that the server made, and the server writes the approval, with the user of the connection as the one who gave it. 1.1 also has two new error codes: `busy` for "ask again later", and `stale` for a plan that no longer waits or no longer fits the system.

```json
{"protocol": {"major": 1, "minor": 0}, "id": 7, "operation": "status", "parameters": {}}
{"protocol": {"major": 1, "minor": 0}, "id": 7, "answer": {"kind": "ferox-status", "schemaVersion": 1, "kernel": {}}}
{"protocol": {"major": 1, "minor": 0}, "id": 7, "error": {"code": "unknownOperation", "message": "there is no operation `run`"}}
```

| The client speaks | The server speaks | Result |
| --- | --- | --- |
| 1.1 | 1.1 | Works. |
| 1.0 | 1.3 | Works. The client ignores fields of `hello` that came later. A status or a record with a later `schemaVersion` is refused by the client with both numbers, and everything else works. |
| 1.3 | 1.0 | Works for what 1.0 has. The client knows from `hello` what that is, and a later operation gets `unknownOperation`. |
| 2.0 | 1.0 | Refused with `unsupportedProtocol`, and the reply says `1.0`. Nothing else of the message is looked at. |

`protocol` and `id` are in every message of every major version, and `error` in every refusal. [The tests](../../crates/ferox-api/tests/protocol.rs) send each row over a socket or through the same function.

## feroxd and its callers

`feroxd` is the one privileged program. It joins the other crates and answers the local protocol. [Its unit](../../crates/ferox-daemon/systemd/feroxd.service) is not in the image yet ([CORE-008](https://github.com/Astraive/Ferox/issues/384)), and nothing in Ferox needs it to start, to be repaired or to be managed by hand: root can use pacman and every other tool as before.

**Who asks.** Everybody can connect. The kernel says which user made the connection (`SO_PEERCRED`), and nothing in a message can. A program that hands its connection to another one speaks for its own user. One user has at most 8 connections, all ordinary users together 64, and root is always let in. A connection that is silent for 30 seconds ends.

**What each may do.** The rules are in [`Policy`](../../crates/ferox-security/src/policy.rs), and no file and no message can change them. Everybody may read the status, ask for a plan, and see the operations that they asked for or approved. Only an administrator may say yes to a plan, read a whole record, and give a root back. Administrators are root, and the user that `feroxd` itself runs as, who has its rights already. Being in the group `wheel` is not enough: `sudo feroxctl approve` is the explicit step.

**How that is kept.** For each connection there is a `Guard`, which is the only `Service` that the daemon offers, and the only code that calls the daemon's `Host`. A new operation of the protocol does not compile until the guard has a rule for it. The guard also compares what a provider proposes with what was asked for: the same root, the same requester, the same rules, and only kinds of effects that a change of packages can have. A provider that also wants a restart is refused.

**From a request to a change.** A plan waits in memory for 15 minutes, at most 16 for one user and 256 for all, and is forgotten when the daemon ends. When all places are taken, an ordinary user is told to come back, and an administrator gets the place of the oldest plan of an ordinary user, so nobody keeps root out. A yes takes it out, so it counts once, also when two arrive together. Then everything goes the way of [the next section](#changing-a-system): locks, a fresh look, the record, a second look, the provider, and a look at the end that decides what is written. If the locks are taken, nothing has begun, and the plan waits again.

**A stop and a crash.** On `SIGTERM` the daemon lets an operation that has begun come to its end, and begins no other. If it is killed, the operation has no end in its record, and its root is frozen. The next daemon says so in its log, continues nothing, and waits for `reconcile`. The provider's own lock can be left too, as pacman's can, and only a person removes it.

**What a person reads.** `history` and `diagnosis` are made by [`diagnose`](../../crates/ferox-security/src/diagnosis.rs) from the record, which stays as it is. Besides what `Redacted` hides, it leaves out every path below a home directory or a mounted medium as a whole, and tokens of well-known services. A path can have spaces, so in doubt more is hidden: everything up to its closing quote, the next `: ` or the end. The kinds of states and next steps are a closed list, so another program can read them too.

## Changing a system

Every crate that changes something does it through these types of `ferox-core`, whether it installs packages, writes configuration or restores a checkpoint.

| Step | Type | What holds |
| --- | --- | --- |
| Propose | `Proposal` | One root in one state (`Target`), who asked, the provider with the version of its contract, the policy revision, the exact source, every effect, and what is unknown or not covered. A request for two roots is two proposals. |
| Freeze | `Plan` | Nothing in it can change any more. Its fingerprint is the SHA-256 of all of it. It is only in memory. |
| Approve | `Approval` | One actor's yes to one fingerprint, for at most 24 hours and one use. It names the kinds of effects, so that a yes to a package is no yes to a restart. A plan with an unknown effect cannot be approved, and one with two different effects on the same thing, or with characters that do not show, cannot be made. The operation gets its ID here. |
| Begin | `Operations::begin` | See below. The answer is an `Operation`, which holds the root. |
| Work | `Operation::start` | Looks once more, then records the checkpoint, or that there is none. Only then does the provider begin. |
| Finish | `Applying::finish` | Takes the effects that a fresh look found. All of them and no other: committed. None: unchanged. Anything else: partial. A provider that says "done" counts for nothing. |
| Look at it | `Operations::reconcile` | Only for an operation that was lost or partial. Records who looked and what is there, and gives the root back. |

An `Effect` is one change of one thing: its kind, its name, and its state before and after. So the same form holds a package version, the digest of a file, a boot entry and a running service, and what was planned can be compared with what was seen. Effects are in the order of the text of their kind, then of their name.

A preview reads what is on the system already. When it needs newer package lists or a download, that is a proposal of its own, with its own approval.

`begin` does this, and nothing is written before the second step:

1. Check the approval by itself: the plan, the time, the scope.
2. Take the lock of the root at `/run/ferox/locks/`. Another operation of Ferox on this root ends here with "busy" when the caller's patience is over.
3. Wait until one look finds all locks of others free, such as pacman's `db.lck` and a lock file of Scud. Ferox never takes, breaks or removes one.
4. Read all records. One that was used for this approval, one that left this root uncertain, or one that cannot be read ends it.
5. Look at the system again and compare root, inventory, policy, source and provider with the approval. A lock that someone took during this look ends it, because the look can have seen half of a change.
6. Write the record.

Then the checkpoint is made, which takes time. `start` does step 5 again after it. If anything changed, the operation ends as unchanged, and its approval is used. What is left is the moment between `start` and the lock of the provider, and only the provider can close it. **This is part of its contract:** it takes its own lock, compares the generation of the root with the one in the plan under that lock, and changes nothing if they differ.

An operation that is lost, with its process or by a forgotten end, leaves its lock free and its record open. **Its root is then frozen:** the next operation is refused and names the lost one. A partial result freezes it too. Nothing is continued or repeated by itself. Other roots and everything that only reads go on.

A person looks at the frozen root and says so with `reconcile`, which adds the state `reconciled` to the record and leaves the rest of it as it was. It takes the same locks, so it cannot meet an operation that still runs. It repairs nothing: a repair or another try is a new plan with a new approval. `feroxd` names lost operations at its start, and `feroxctl history` leads a person through this.

## Records

Each approved operation has one file at `/var/log/ferox/operations/`, which only root can read. It has the plan, the approval, and each state with its time. The history only grows: approved, applying, finished, and reconciled where somebody had to look.

**Why below `/var/log`.** [`ferox-restore`](rollback-boundary.md) puts an older `/` in the place of the current one, and `/var/lib` goes back with it. Records there would go back too. An approval that was used after the snapshot would count again, an operation that left the root uncertain would be forgotten, and a snapshot that was taken as the checkpoint of an operation would hold that operation as begun. `/var/log` is a subvolume of its own, `@log`, that every restore keeps in the layout of `ferox-install`. The restored system and the replaced one have the same history, and a rescue finds it without a root that starts. The records are a log, as pacman's is. A subvolume only for them would need a new layout and a change of systems that exist. Its price: whoever empties `/var/log` deletes them too.

After a restore, the last operation can be one that no longer shows in `/`. Its record stays true, because it says what was seen then. The next plan is made from the system as it is now. If the restore was the way back from a lost operation, its root is still frozen, and `reconcile` records that a person has looked.

- A file is written beside its place, flushed, renamed, and its directory flushed. A process that is killed at any of these moments leaves the old record or the new one. A left `.tmp` file is ignored.
- The file holds a digest of its record. Damage is found also where the text still reads well.
- A record that is damaged, or has a schema version that the program does not know, stops new changes on every root, because nobody knows which one it was about. It is left as it is.
- A record stays at least until its approval has expired and somebody has settled it. One that is removed earlier makes its approval usable again, or hides an uncertain root. Nothing in Ferox removes records yet.
- A migration to a later version ([CORE-011](https://github.com/Astraive/Ferox/issues/387)) keeps the original file, the IDs and the fingerprints. An older program refuses a newer record and never writes it back.

The digest finds accidents, not an attacker: whoever can write as root can also make a new one. Without its directory of records, a system looks like one that never had an operation.

## How it is checked

[scripts/check-workspace.py](../../scripts/check-workspace.py) asks `cargo metadata --no-deps` for the members and compares them with the inventory: name, path, build targets and use of each other, also for tests and build scripts. It refuses a member without code or without a test, a directory without a member, a circle, a crate that is neither from this workspace nor from crates.io (also in `Cargo.lock`, so also one that another crate uses), a `[patch]` or `[replace]` table, a toolchain without an exact version, and a missing `Cargo.lock`. [Its tests](../../scripts/test-check-workspace.py) change copies of the real workspace in each of these ways.

The tests of operations use a made-up root and a made-up provider, in directories that they delete. One reads a [whole record](../../crates/ferox-core/tests/fixtures/20261227T130700Z-9f86d081884c7d65.json) that Python made from the rules on this page, with every kind of effect and every state, and has to write the same bytes. They kill a real process at each step of a write, and race three processes for one root and kill the one that holds it. A killed process is not a power cut: that the disk keeps what was flushed is not tested. No package manager and no restore was run. That the records are in `@log` is compared with the layout in `ferox-install`.

[The tests of the daemon](../../crates/ferox-daemon/tests/feroxd.rs) start the real `feroxd` and ask it over its socket: a change from the plan to the record, a yes that comes twice, messages that are cut, too long, of another version or with a made-up identity, a daemon that is killed or stopped in the middle, and a second daemon. As root they also ask as another user, and as many who take every place for a plan and every connection. [Those of `feroxctl`](../../crates/ferox-cli/tests/with_daemon.rs) do the same by the command line, and look for made-up secrets in everything that it prints about a lost operation.

[The workflow](../../.github/workflows/check-workspace.yml) runs that, formatting, Clippy and the tests. It also builds the image, starts it on BIOS and UEFI, and compares `feroxctl status` with what `uname`, `findmnt`, `stat` and the firmware's variables say there. Then it installs the unit of `feroxd`, uses it as the user `live` and as root, and kills it in the middle of a change. The programs are on a second disk in these tests, because the image does not have them yet ([CORE-008](https://github.com/Astraive/Ferox/issues/384)). No physical computer was used.

[Another workflow](../../.github/workflows/check-scud-adapter.yml) builds Scud at the revision that [the description of its interface](../../crates/ferox-scud/interfaces/scud.json) names, and lets Ferox ask it in the disposable Arch root of Scud's own tests. It compares the conversation with a written one, pacman's records with Scud's, and every file of the root before and after.

The toolchain is pinned in `rust-toolchain.toml`, and `Cargo.lock` is part of the repository. Unsafe code is forbidden in every crate.
