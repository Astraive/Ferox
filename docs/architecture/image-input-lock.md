# Image input lock

[image/inputs.lock.json](../../image/inputs.lock.json) names the exact bytes that may enter a Ferox image build. It turns the [input policy](image-input-policy.md) into one file that a program can check. It is a record, not an approval: every redistribution entry says `unreviewed`. The base and snapshot are accepted; the policy's other holds and the F0 decision stay open.

**The build takes its inputs from this file.** Before it assembles the image, its recipe and its build system must be the locked ones, and the finished image must hold exactly the locked packages. [Image input admission](image-input-admission.md) has the steps. The lock is made from [image/inputs.json](../../image/inputs.json); a test keeps the two files in agreement.

## What it holds

| Field | Meaning |
| --- | --- |
| `kind`, `schemaVersion` | The envelope. It is read first, and an unknown version stops everything. |
| `architecture` | The target, `x86_64`. A package is for it or for `any`. |
| `snapshot` | A date as the alias, and the digest of each package index. The digests are the identity. The order is pacman's preference. |
| `recipe` | The recipe, and the operations in the order they run. The recipe is `image/chroot-build.sh`. Its `revision` is the id that git gives the file's bytes, not a commit: `git cat-file blob ID` prints the file in any clone that has it, and a new author or another history does not change it. The profile in `image/profile`, of which `mkarchiso` runs `profiledef.sh`, is not part of the lock; the build receipt names its digest as the job's `profile`. |
| `verification` | pacman's signature policy, which must require package signatures, and the locked package that holds the trusted keys. |
| `artifacts` | Files that are not packages: the signed Arch bootstrap system, by its release date. |
| `requested` | The packages asked for, for the `build` system and for the `image`. |
| `packages` | Everything those need, one line each: origin, version, file, size, digest, licenses as declared, needs and disposition. |
| `note` | Optional text for people. |

A package key is `target:repository/name`, for example `image:core/glibc`. The build list is the whole build system: archiso, the keyring, and Arch's `base` and `arch-install-scripts`, which the bootstrap system is made of, with everything they need. The build starts from the bootstrap system and lets pacman replace what is older than the snapshot. A package that needed no replacement was unpacked with the bootstrap system, so its bytes are covered by that file's digest and signature, and the lock names the package file of the same version.

An address must have the snapshot's date or the bootstrap's release as a directory, and no query, so `latest` is refused. A package that nothing asks for is refused as well.

Versions are strings in pacman's spelling. Digests are written `algorithm:hex`, with the algorithms and lengths each input class accepts in [lock.py](../../image/ferox_image/lock.py). A disposition other than `unreviewed` needs a `review` that points to the decision.

The reader records dispositions and does not act on them; an `excluded` package can be listed.

The reader refuses a lock with one diagnostic per wrong field. Each has a stable code, a JSON Pointer and, where there is one, the affected input. Nothing is looked up, and no partial lock is returned.

## What a change means

The **identity** is the SHA-256 of the lock's content in one canonical spelling. A receipt belongs to the identity it was made for.

| Change | Identity | Earlier receipts |
| --- | --- | --- |
| The note, or the order of keys or package rows | Same | Still apply. |
| Only an address; the bytes keep their digest | Same | Still apply. Record the new retrieval, as [OSB-008](base-candidates/specify-which-inputs-can-be-replaced-without-reopening-a-decision.md) describes. |
| The recipe's bytes, or the order of operations | New | Stay true for the old plan. The new one starts without any. |
| A version, digest, byte count or disposition | New | The same. The candidate is `pending-reconciliation` until the new lock is reviewed. |

The [OSB-028 record](../../tests/evidence/records/osb-028.json) shows a comment, a recipe change and an unreviewed byte count side by side.

## Use it

```sh
python3 scripts/lock-image-inputs.py show image/inputs.lock.json
python3 scripts/lock-image-inputs.py compare OLD.json NEW.json   # fails when the identity differs
```

After a change of the snapshot, the package list or the lock tools, the [lock workflow](../../.github/workflows/check-image-lock.yml) downloads the pinned indexes, lets pacman resolve the lists again and compares the result with the committed file. If they differ, the job fails and prints the right file; review it and commit it. With pacman and the two index files at hand, `write` does the same locally:

```sh
python3 scripts/lock-image-inputs.py write --indexes DIR --output image/inputs.lock.json
```

The recipe is read from the checkout. After a reviewed change of `image/chroot-build.sh`, make the lock again; until then a test fails.

## Receipts of the earlier spelling

Until December 28, 2026, `revision` named a commit, `52575fea770d520b0045bd257dfb8f054b9a6594`. That commit left the history when the authors of all commits were corrected on December 27; it is `37c44b82571f6a62fb64c0119636bdad2c831562` now. The lock that named it has the identity `sha256:8048a0ec8a32802f34fd064d88f1baabac627e06e3229adf7c0f4f016007229d`, and the file the SHA-256 `12b2ab550fe9c7b3079d8069472c432d2205814d2b3e3d0326a5d0a9118ef80d`. Receipts and run logs from before keep those values, for example [that of two builds on separate computers](../../tests/boot/observed/two-builds-receipts.json): they say what was run, and are not changed.

The lock `sha256:15f8db4fd729547d15d79f065f2f50ecff25b98a3a31067b18768c24fb6c9089` replaced it. `compare` shows one difference, `/recipe/revision`. Both name the same recipe: `image/chroot-build.sh` in that commit is the blob `b5092809c3e1b46b21066b84bbce759b55f65984`, and the digest of each operation, `sha256:f8994b3b22587a071d6507de36d95ba4bc08c2047014883262a214bbdf0bec8a`, is the same in both. Snapshot, packages, artifacts and policy are equal too. An old receipt still belongs to the old identity; this is the reason to read it as one about the same inputs, not a new run.
