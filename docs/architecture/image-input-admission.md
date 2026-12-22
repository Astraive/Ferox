# Image input admission

The [input lock](image-input-lock.md) says which exact files may enter an image build. This page is about getting those files, and only those, in front of the build.

`scripts/build-iso.sh` builds only from an admitted input directory. It downloads nothing in any other way.

## Acquire

```sh
python3 scripts/acquire-image-inputs.py --store DIR [--offline] [--preload DIR]... [--mirror URL]... [--report FILE]
```

The command first reads the package indexes that the lock pins, then every object they list. It succeeds when the store holds all of them. Otherwise it names every missing object with all packages that need it.

| Situation | Result |
| --- | --- |
| An index address answers with a newer index | `unavailable-revision`. No package is looked for. |
| An index cannot be had, or has the right digest but is no index | `unavailable-catalog` or `unreadable-catalog`. The same. |
| The index says something else about a package than the lock | `catalog-mismatch`, for each field. |
| The index lacks a locked package | `no-candidate`. |
| The index lacks the locked provider of a capability | `unresolved-provider`. Other providers are named, not used. |
| No source has a listed object | `unavailable-object`, with every attempt. |
| A source has other bytes under the locked name | `content-mismatch`, with every attempt. |

### Where bytes come from

The store, the `--preload` directories and the mirrors are asked in this order. Without `--mirror` those are the addresses in the lock. With it, they are the given addresses with the same paths, in the given order. A preload directory holds files under their own names, like pacman's cache.

None of them can change what is accepted, since the locked digest decides. The report keeps the plan, which depends only on the lock, apart from the observations of this run.

### Transfers

- An object is in the store's `objects` directory, under its digest, only when it is whole and has the locked digest. Unfinished bytes stay in `partial`.
- A source gets three attempts (`--attempts`), with pauses of 2 and 4 seconds. Only failures that may pass are tried again: no connection, HTTP 408, 429 and 5xx, and transfers that end early. A malformed reply counts as no connection. A connection may be silent for 30 seconds, and a transfer may take 30 minutes. It ends when more bytes arrive than the lock says, or than a fixed limit for files whose size the lock does not have.
- An interrupted transfer continues only from the same address with the same strong ETag. Otherwise it starts again from the first byte.
- Runs that share a store share transfers. A second run waits for the first one's object. If the first run ends, the second takes over.

A stored object is compared with its digest on every run, and is fetched again if it changed. A detached signature has no digest in the lock. Only a file with the form of one signature is kept, so that an error page from one source does not hide a good file at the next; whether it is the right one shows when it is checked. If it is not, delete it from the store to fetch it again. A redirect may not leave TLS.

Complete does not mean trusted: signatures are not checked here.

## Admit

```sh
python3 scripts/admit-image-inputs.py admit --store DIR --output NEW [--report FILE]
python3 scripts/admit-image-inputs.py check NEW     # right before the build reads it
```

`admit` checks every object of the lock again and then makes the input directory: `index/`, `artifacts/` and `packages/` with the files under their own names, and `admission.json`. Beside each package is its signature from the pinned index, because pacman uses a cached package only with that file. The marker names the lock and the proof of each file. The directory gets its name last. If anything fails or the run stops, there is no directory. `check` compares all files, proofs and signatures once more and refuses files that the lock does not name, and every symbolic link. An unfinished `NEW.part` that an earlier run left is not deleted for you. On one file system the directory and the store share the files, so a build that writes to them also changes the store; both notice it at the next check.

| Class | What verifies it |
| --- | --- |
| `index` | The digest in the lock. Arch does not sign its indexes. |
| `artifact` | The digest, and a good signature by the one key that the lock names. |
| `package` | The digest, and a good signature from the pinned index by a packager for whom the keyring vouches. The name, version, architecture and base in the archive must be the locked ones. |

A proof has one of these states:

| State | Meaning |
| --- | --- |
| `verified` | All of the above holds. |
| `content-mismatch` | The bytes are not the locked ones. The signature is not looked at. |
| `rejected` | There is a signature, but it is bad, not exactly one, or by an unknown, untrusted, expired, revoked or other key. |
| `unverified` | The bytes are right, but the signature or the keyring is missing. |
| `missing` | The object was not acquired. |

Every package that needs a failed one is `blocked`, with the cause. The findings are complete: one failure does not hide another.

### Trust

The anchor is the reviewed lock. It pins the `archlinux-keyring` package by digest, and all keys come from that package. GnuPG checks signatures in a new, empty home that is set up the way `pacman-key` does it: a throwaway local key vouches for the main keys, and three main keys have to vouch for a packager. The keyring package is itself signed by such a packager, but that only confirms it; it cannot replace the review of the lock.

Expired keys are refused, which is stricter than pacman. An old lock therefore stops being admissible once a packager's key in its keyring expires. Make and review a new lock then.

A proof holds for one object, one signature and one policy revision. It is not signed. `check` protects against mix-ups, damage and changes since the admission, not against someone who can rewrite both the directory and the lock.

### What the build does with it

1. The [target plan](image-targets.md) and the recipe of the lock are checked first. A build that may not be made asks for nothing.
2. `acquire` fills `WORK/cache`, which is the only step that uses the network. With `--offline`, everything has to be there.
3. `admit` makes an input directory for this one build, and every package is searched for programs of another processor.
4. The bootstrap system, the indexes and pacman's cache come from that directory. Its files are read-only. `check` runs again right before each stage, and the packages cannot be written during it. pacman checks the signatures once more.
5. The prepared build system must hold exactly the locked build packages and the [pinned tools](image-toolchain.md), and the finished image exactly the locked image packages.

A failure at any point, also a full disk, leaves no output directory: [the result appears in one step](clean-builds.md). The build receipt names the lock's identity and the digest of `admission.json`, and counts the objects that were in the store already.

## Evidence

The records [BLD-002](../../tests/evidence/records/bld-002.json) and [OSB-034](../../tests/evidence/records/osb-034.json) to [OSB-043](../../tests/evidence/records/osb-043.json) use a made-up archive on local servers, and so do [BLD-003](../../tests/evidence/records/bld-003.json) and [OSB-044](../../tests/evidence/records/osb-044.json) to [OSB-050](../../tests/evidence/records/osb-050.json), with throwaway keys. [make_input_mirror.py](../../tests/evidence/make_input_mirror.py) shows how it was made. The [input workflow](../../.github/workflows/check-image-inputs.yml) acquires the objects of the real lock from the Arch archive, repeats that without a network interface, verifies them with the real keyring, and shows that one changed byte stops the admission. The [image workflow](../../.github/workflows/image-job.yml) builds the image from the admitted files twice, in two fresh directories, and stops a build that lacks one of them.
