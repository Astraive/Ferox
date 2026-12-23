# Image input lock

[image/inputs.lock.json](../../image/inputs.lock.json) names the exact bytes that may enter a Ferox image build. It turns the [input policy](image-input-policy.md) into one file that a program can check. It is a record, not an approval: every redistribution entry says `unreviewed`. The base and snapshot are accepted; the policy's other holds and the F0 decision stay open.

**The build takes its inputs from this file.** Before it assembles the image, its recipe and its build system must be the locked ones, and the finished image must hold exactly the locked packages. [Image input admission](image-input-admission.md) has the steps. The lock is made from [image/inputs.json](../../image/inputs.json); a test keeps the two files in agreement.

## What it holds

| Field | Meaning |
| --- | --- |
| `kind`, `schemaVersion` | The envelope. It is read first, and an unknown version stops everything. |
| `architecture` | The target, `x86_64`. A package is for it or for `any`. |
| `snapshot` | A date as the alias, and the digest of each package index. The digests are the identity. The order is pacman's preference. |
| `recipe` | The Ferox commit that holds the recipe, and the operations in the order they run. The recipe is `image/chroot-build.sh`. The profile in `image/profile`, of which `mkarchiso` runs `profiledef.sh`, is not part of the lock; the build receipt names its digest as the job's `profile`. |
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
| The recipe commit, or the order of operations | New | Stay true for the old plan. The new one starts without any. |
| A version, digest, byte count or disposition | New | The same. The candidate is `pending-reconciliation` until the new lock is reviewed. |

The [OSB-028 record](../../tests/evidence/records/osb-028.json) shows a comment, a recipe change and an unreviewed byte count side by side.

## Use it

```sh
python3 scripts/lock-image-inputs.py show image/inputs.lock.json
python3 scripts/lock-image-inputs.py compare OLD.json NEW.json   # fails when the identity differs
```

After a change of the snapshot, the package list or the lock tools, the [lock workflow](../../.github/workflows/check-image-lock.yml) downloads the pinned indexes, lets pacman resolve the lists again and compares the result with the committed file. If they differ, the job fails and prints the right file; review it and commit it. With pacman and the two index files at hand, `write` does the same locally:

```sh
python3 scripts/lock-image-inputs.py write --indexes DIR --recipe-revision COMMIT --output image/inputs.lock.json
```

The workflow keeps the recipe commit that the lock names. After a reviewed change of `image/chroot-build.sh`, commit it and make the lock again with that commit; until then a test fails.
