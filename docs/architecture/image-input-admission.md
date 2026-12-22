# Image input admission

The [input lock](image-input-lock.md) says which exact files may enter an image build. This page is about getting those files, and only those, in front of the build.

**The build does not use this yet.** `scripts/build-iso.sh` still downloads with curl and pacman.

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

## Evidence

The records [BLD-002](../../tests/evidence/records/bld-002.json) and [OSB-034](../../tests/evidence/records/osb-034.json) to [OSB-043](../../tests/evidence/records/osb-043.json) use a made-up archive on local servers. [make_input_mirror.py](../../tests/evidence/make_input_mirror.py) shows how it was made. The [input workflow](../../.github/workflows/check-image-inputs.yml) acquires the objects of the real lock from the Arch archive and repeats that without a network interface.
