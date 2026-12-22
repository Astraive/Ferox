# Kernel patch series

Ferox's own changes to the kernel are one ordered, reviewed series for one exact source tree. A patch file is not approved because it is in a directory. Reader and checks: [kernel_patches.py](../../image/ferox_image/kernel_patches.py).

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
- `patches`, in the order they are applied. Each has an `id`, the `path` and `digest` of its file, the ids it `requires`, and the options it needs in `configuration`. An empty `configuration` says that it needs none.

A series is used whole or not at all, because without one patch it would be another series. Before the first source file changes, these checks run in this order:

1. The ids are unique, and every patch comes after the ones it requires. The order is never changed to fit.
2. Every patch is admitted, and the series has a review.
3. The options that the patches need are in the configuration or declared as a local override, and nothing contradicts them.
4. Every patch file has its recorded digest.
5. The pristine tree has the recorded digest.

Only then is the pristine tree copied, and the patches change the copy. The pristine tree is never written to.

Ferox has no source route for a kernel yet, so nothing in the image build applies a series. The rules are tested with [made-up patches](../../tests/evidence/fixtures/kernel-patches/) on a made-up source tree. A real patch first needs an approved way to build the kernel.
