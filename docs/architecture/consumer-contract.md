# What Ferox uses of Scud

Scud installs packages, and Ferox decides whether it uses Scud for that. This page says which parts of Scud Ferox may use, what each part has to prove first, and what is still open. It is the decision that [BRG-007](https://github.com/Astraive/Ferox/issues/313) asks for. Who owns what is in the [package boundary](host-package-transaction-boundary.md), which this page does not change.

A host without Scud is complete. Everything here is about more than that, and nothing here allows a change: that takes a [plan and an approval](rust-workspace.md#changing-a-system).

## The surfaces

Scud is not used as a whole. Each surface has its own version and its own requirements, and is admitted or held for itself. [`REQUIREMENTS`](../../crates/ferox-scud/src/consumer.rs) is this table, and a test compares the two.

| Surface | Versions | Capabilities that it has to name | Receipts | Only with |
| --- | --- | --- | --- | --- |
| `discovery` | 1.0 to 1.x | none | none | none |
| `inventory` | 1.0 to 1.x | `install-reasons` | none | `discovery` |
| `preview` | 1.0 to 1.x | `preview-writes-nothing`, `stable-plan-id` | none | `discovery` |
| `nativeExecution` | 1.0 to 1.x | `approval-by-plan-id`, `repeatable-request`, `scoped-cancel` | 1.0 to 1.x | `inventory`, `preview`, `recoveryReceipts` |
| `isolatedRoots` | 1.0 to 1.x | `root-identity` | none | `discovery` |
| `recoveryReceipts` | 1.0 to 1.x | `observed-outcome` | 1.0 to 1.x | `discovery` |

What a surface lacks is named, one reason for each. A capability that Ferox does not know is an addition and changes nothing. If the provider lists one in `mandatory`, a reader has to know it, and Ferox holds that surface and what builds on it. Nothing is tried to find out whether it works.

A version in a program's name and the name of a release say nothing about an interface. With only those, all six surfaces are held.

## What Scud has today

| Surface | Command | State in Ferox |
| --- | --- | --- |
| `discovery` | none | Scud prints no description of itself. Ferox has [one of its own](../../crates/ferox-scud/interfaces/scud.json), written from Scud's reference and schema at one revision. |
| `inventory` | `scud --json list` | Used, through `Connection::inventory`. |
| `preview` | `scud --json install --dry-run`, `remove`, `update` | Used, through `Connection::preview`. |
| `nativeExecution` | `scud install --plan ID --request ID` | **Held:** `scoped-cancel` is missing. Ferox has no code that starts it. |
| `isolatedRoots` | `scud --json env list` | Used for looking, through `Connection::isolated_roots`. |
| `recoveryReceipts` | `scud --json history` | Used, through `Connection::receipts`. |

An answer is only used if it belongs to its question and to the end of the program:

- It names the command and the root that were asked for. The plan of a preview has to name the same change, package and root for itself.
- An inventory that has a package twice is refused as a whole, Scud's as well as pacman's, because nobody can say which record is the right one.
- The exit status is the one that Scud's reference has for its result. A program that a signal ended gave no answer, whatever it printed.
- One answer has a time limit, and it covers everything that Scud starts for it. What still runs in its process group is stopped with it.

## A tested build, not a range

The versions above say what Ferox could read. They do not say that somebody tried it. For that there are three documents, and Ferox uses a surface only when all three agree with what is installed:

1. **The manifest** (`ferox-compatibility-manifest`) pins one host image, one build of the provider, the description of its interface and the examples that both were compared with, each by its SHA-256, and names the surfaces that were looked at. A host without a provider has `"provider": null`, and that is a whole record. A pin that is missing is named, and the record then admits nothing.
2. **The statement** (`ferox-compatibility-statement`) says that somebody found this manifest good, for these surfaces, this architecture and a limited time. It is signed with Ed25519 over its canonical JSON.
3. **What is installed.** `Connection::open` takes the digest of the program and of the description, and compares them. Before each use it takes the digest of the program again and looks at the time, and it starts exactly the file that it has just read.

An admission ends at its last moment. It also ends when another authority or other rules take over, even if it had time left. When nobody can trust the clock, nothing is used, and that is a reason of its own. In every one of these cases the packages of the host can still be managed with pacman.

Files of these kinds have one text for their digest: [canonical JSON](rust-workspace.md#documents-and-their-versions). A field that is not known is refused, except below `extensions`.

## The first look at an existing system

Scud can come to a system that has packages already. Ferox then compares pacman's own records, which it reads itself, with Scud's inventory. pacman's word on why a package is there is the one that counts. A reason that is missing is unknown, and never "not needed". Any difference is shown with the source of both sides, and as long as there is one, or one unknown reason, no unneeded package is offered for removal. The comparison installs, removes and claims nothing.

## One update, two owners

`ferox-updates` holds the conversation about one update. Its [messages](../../crates/ferox-scud/src/contract.rs) are the same for every provider, and [nine written conversations](../../crates/ferox-updates/tests/host-protocol/) with their traces show each rule:

- A version is agreed on first. Without a shared one, both ranges are named and nothing else is asked. Only the first `hello` counts. A later one that says anything else takes the agreement back, so a plan is not applied without the guarantee that it was shown with, and none opens a session that has ended.
- A plan names the guarantees that it rests on. One that the provider lacks stops the question. An extra that the plan does not need is no problem.
- Every answer names its request, its machine and its root. An answer to nobody's question changes nothing, and one about another machine is kept away from the plan.
- A field that the host does not know is a note. An extension in `mandatory` that it does not know ends the question.
- Progress is for people. Only an acknowledgement ends an operation, and even then the host looks at the root itself. A connection that ends without one leaves the operation open, and its root frozen.
- A failure has a category with one next step. An unknown one is recorded as it is, and nothing is tried again because of it.
- A cancel names one request. If the change had been made already, it is accounted for as made.
- Without a provider, nothing can be changed, and what the host has recorded can still be read.

Scud has no such messages. It answers each command with one process, so `Connection::answer` turns a command and its result into them.

## What is open

| Question | State | Who decides |
| --- | --- | --- |
| The key that signs statements, and where it is kept | **Hold.** Ferox has no key. The tests make their own, so no real build of Scud is admitted anywhere. | The project owner |
| How Scud changes the host: its command line, or a lasting connection | **Hold.** `nativeExecution` stays held until Scud can give up one request. | The owners of Ferox and Scud |
| A description that Scud prints itself | Ferox keeps its own for each revision until then. | Scud |
| The ID of the machine in Scud's answers | Scud does not name it. `Connection::answer` adds the one of this machine, which is true for a program that runs here. | Scud |

This decision has to be looked at again when Scud changes `schemaVersion`, prints a description of itself, or is asked to change a host.
