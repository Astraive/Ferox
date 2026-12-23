# Boot test fixtures

[tests/boot/fixtures.json](../../../../tests/boot/fixtures.json) registers every reusable part of the boot tests that is not Ferox: the firmware of the virtual machines, the stand-ins that calibrate the boot harness, and the files of small media.

| Field | Meaning |
| --- | --- |
| `class` | `generated` by this repository, `vm-firmware`, or `reference-distribution`: made by or from another distribution. An image of Ferox is never a fixture, and neither is an image or a log of a person. |
| `files` | Each file with its SHA-256. |
| `place` | `repository`, `runner` for what is installed on the computer that runs the tests, or `beside` for what a script made for one run. |
| `source`, `scope`, `consumer` | Where it comes from, what it may be used for, and which file uses it. |
| `disposition`, `redistribute` | What happens to it after a test, and whether it may be passed on. |

## Check it

```sh
python3 -B scripts/check-boot-fixtures.py             # the files of this checkout
python3 -B scripts/check-boot-fixtures.py --runner    # also the firmware of this computer
```

- `tests/boot/check-harness.sh` runs it with the firmware, the stand-ins that it made, and the receipts about them. A stand-in with another byte, and one that was offered as an image of Ferox, have to be refused.
- `scripts/check-evidence.py` accepts no receipt about an image that was seen with unregistered firmware, that names no firmware of its virtual machine, or that is about a fixture.

A stand-in differs from run to run, because Ubuntu updates the kernel in it. `make-fixture.sh` therefore writes a small register beside each one, with the version and the digest of the kernel. The harness prints it as a `LINEAGE` line.

## Change a fixture

When Ubuntu updates its firmware, the check stops with `unknown-provenance` or `altered-fixture`. Look at the package that brought it, put the new digest beside the old one's place in the register, and say so in the pull request. Older receipts keep the digest that they were made with, so add a row for the new firmware instead of changing the old one while they are in use.

The cases are in the record of [VER-002](../../../../tests/evidence/records/ver-002.json).
