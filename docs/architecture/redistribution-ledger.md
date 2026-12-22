# Redistribution ledger

The ledger lists every input of the [lock](image-input-lock.md): whether the image passes it on or only the build uses it, where it comes from, and which review evidence there is. It follows the [disposition worksheet](base-candidates/draw-the-redistribution-boundary-for-the-bootstrap-chain.md).

**No real component has been reviewed.** With the committed lock, every package of the image is `pending`. The distribution and licensing reviewer makes the decisions; the ledger only checks that they still fit. It approves no release.

```sh
python3 scripts/list-redistribution.py --inputs DIR --output FILE [--reviews FILE] [--root ROOT] [--require-eligible]
```

`DIR` is an [admitted input directory](image-input-admission.md).

## Verdicts

| Verdict | Meaning |
| --- | --- |
| `not-distributed` | Only the build uses it. |
| `eligible` | A review approves exactly these bytes, and all evidence it needs is there. |
| `pending` | Anything else, with the reasons. |
| `excluded` | The review excludes it, but it is in the image. |

A component is pending for one or more of these reasons:

| Reason | What to do |
| --- | --- |
| `unreviewed`, `missing-review` | Review it, and point the lock at the review. |
| `stale-review` | The package changed after its review. An approval is not inherited; review the new one. |
| `conflicting-decision` | The lock and the review disagree. |
| `missing-source` | Name the upstream archive and its digest. |
| `missing-notice`, `changed-notice` | The notice is not in the image, or has other content than the reviewed one. |
| `unreviewed-resource`, `missing-resource-source`, `stale-resource` and others | Decide about each firmware or boot file. |
| `open-conditions` | The approval has conditions. There is no way yet to record that they are met. |

Files below `usr/lib/firmware/` and `boot/` are embedded resources: device firmware and the processor microcode. Boot loaders elsewhere, such as those of systemd-boot, Syslinux and GRUB, and the kernel belong to the review of their package. Each needs its own decision and source. An approved package does not cover them, and a file that no review lists counts as unreviewed. A review can list other files the same way.

The ledger also gives the digest of the Arch recipe that each package names in its `.BUILDINFO`.

## Files in the finished image

With `--root`, every file and link of a finished root is compared with the packages. A directory that cannot be read stops the command, so run it as a user who can read the whole root. A file is either exactly what an image package put there, or it is listed as new:

- `build-only-file`: the content is from a package that only the build should use.
- `changed-file`: an image package owns the path, but the content is different.
- `unowned-file`: nothing in the lock explains it. Files made by hooks and by the profile are in this group until there is a way to give them a disposition.

## Review records

A review file has `kind` `ferox-redistribution-reviews`, `schemaVersion` 1 and a list of `reviews`. This [made-up example](../../tests/evidence/fixtures/redistribution/reviews.json) has all fields. To use a review:

1. Add it with the digest of the package file, the source, the notices and each embedded resource. `reviewer` names the person who decided.
2. Set `redistribution` and `review` of the package in the lock. This gives the lock a new identity.
3. Make the ledger again.

There is no committed review file, since there is no review yet.

## Evidence

The records [BLD-004](../../tests/evidence/records/bld-004.json) and [OSB-051](../../tests/evidence/records/osb-051.json) to [OSB-054](../../tests/evidence/records/osb-054.json) use made-up packages and decisions. The [input workflow](../../.github/workflows/check-image-inputs.yml) makes the ledger of the real lock, and compares it with a root made of the real packages' files, with and without a stray build tool.
