# Kernel patch series

Ferox's own changes to the kernel are one ordered, reviewed series for one exact source tree. A patch file is not approved because it is in a directory. Reader and checks: [kernel_patches.py](../../image/ferox_image/kernel_patches.py). A move to a newer source: [kernel_rebase.py](../../image/ferox_image/kernel_rebase.py).

## The current series

[patch-series.json](../../image/kernel/patch-series.json) is **empty, and that is the decision**: the first image uses Arch's kernel as Arch built it. No first target needs a kernel change. Its base is the source tree of the [reviewed kernel](kernel-baseline.md), which already holds Arch's own patch.

An empty list with a review means "no change". A missing file, a missing list or a missing review means that nobody decided, and stops the check.

## When a patch is admitted

Every answer is needed. Without one, the patch stays outside the approved queue, and so does every patch that needs it.

| Question | Field |
| --- | --- |
| Which boot requirement of a target needs it? "It is newer" is not one. | `admission.requirement` |
| What did upstream do with it: accepted, under review, rejected or not sent? With a reference. | `admission.upstream` |
| Who keeps it working in Ferox? | `admission.owner` |
| Which event removes it? | `admission.retireWhen` |
| Where is the decision to admit it? | `admission.review` |
| Who wrote it? | `provenance.author` |
| Where does this exact text come from? | `provenance.source` |
| Which license does it have? | `provenance.license` |
| Where is the decision on publishing it? | `provenance.distribution` |

The program checks that the answers are there. A reviewer decides whether they are good enough.

## What a series says

- `base`: a label for people and the digest of the source tree. The digest counts; a tree with the same version and other content needs a rebase review.
- `patches`, in the order they are applied. Each has an `id`, the `path` and `digest` of its file, the ids it `requires`, the source files it may change in `paths`, the digests of the tree `before` and `after` it, and the options it needs in `configuration`. An empty `configuration` says that it needs none.
- `retired`: patches that the base replaced. Each has the `id` and `digest` it had, the `tree` in which the same change was found, the `upstream` change and the `review` that says they are equal.

A series is used whole or not at all, because without one patch it would be another series. Before the first source file changes, these checks run in this order:

1. The ids are unique, and every patch comes after the ones it requires. The order is never changed to fit.
2. Every patch is admitted, and the series has a review.
3. The options that the patches need are in the configuration or declared as a local override, and nothing contradicts them.
4. Each patch was reviewed on the tree that the one before it leaves.
5. Every patch file has its recorded digest.
6. The pristine tree has the recorded digest. A tree that already has some of the patches is named as such.

Only then is the pristine tree copied, and the patches change the copy. The pristine tree is never written to.

## While it is applied

Each step is recorded with the tree digest before and after it, and the digest of every file it changed. The program stops, and removes the copy, when a patch

- does not apply, or applies only at another line than it names. git would take the second case and mention it; here somebody has to look at the patch again;
- changes a file outside its `paths`, or leaves one of them as it was;
- leaves another tree than the reviewed one.

The copy is called `NAME.partial` until the last patch is in. After an interruption it stays under that name. It is never continued and never used as a base: remove it and start again from the pristine tree.

Afterwards the staged tree is compared with what the last step left, file by file. That also finds a change when the series is empty. Then the tree's own Kconfig settles the options in a directory outside the tree. Kconfig drops an option without a word when its dependencies are off, so every option that a patch or an override asks for has to come back with its value. Nothing may be compiled before that.

```sh
scripts/kernel-records.py stage --source DIR --work DIR --output DIR
```

## When the base changes

1. Each patch is tried on the new tree, forwards and backwards. It is *required* when it fits exactly, *equivalent* when the tree has the whole change in its place, and a *conflict* otherwise. Half a change, another value and moved lines are conflicts.
2. A person resolves each conflict, for example with a new patch file, and gives a decision for every other patch.
3. The program writes a new series with new digests. Equivalent patches move to `retired`. The new series has no review, so it cannot be applied before it gets one.

A patch that needs a retired one keeps saying so. It is held until the retired entry has its evidence for exactly this base. After a further move that evidence is old, and somebody has to find the change in the new tree too.

## What is tested

No package build uses a changed kernel, and the image build does not apply a series. The rules are tested with [made-up patches](../../tests/evidence/fixtures/kernel-patches/) on a made-up source tree; the [evidence](../../tests/evidence/packages/kernel-patch-queue.json) has a reference and a contrasting case for each. The [kernel workflow](../../.github/workflows/check-kernel-records.yml) stages the real reviewed source with the empty series and runs its Kconfig, but does not compile it. A real patch first needs an approved way to build the kernel.
