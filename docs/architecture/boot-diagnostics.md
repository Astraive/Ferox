# Boot diagnostics

A test that starts a virtual machine keeps its whole console in a transcript. For a report that is too long, and it can hold names of the computer that ran the test. The boot diagnostic is the short form ([SYS-014](https://github.com/Astraive/Ferox/issues/1033)): one JSON record that says which artifact was started, how far it came, and why it went no further. Its form is [boot-diagnostic.schema.json](../../schemas/boot-diagnostic.schema.json).

## The words

| `classification` | Meaning |
| --- | --- |
| `usable-shell` | A shell of the live system answered a fresh question. |
| `not-started` | No machine ran, so nothing is known about the guest. |
| `firmware-failed` | The firmware started nothing. |
| `loader-failed` | A boot loader ran, and did not hand over to a kernel with its initial archive. |
| `kernel-failed` | The kernel stopped before the first program of the initial archive. |
| `early-mount-failed` | The initramfs lacked one of [its file systems](early-mounts.md) or its console. |
| `root-selection-failed` | The [medium or its packed root](live-root.md) was not found, not accepted or not mounted. |
| `target-init-failed` | The live root was there, and its first programs failed. |
| `console-timeout` | The live root started, and no shell answered in time. |
| `stage-timeout` | The time was over at an earlier stage. |
| `observation-lost` | The test stopped, or the console or the machine itself was lost. |

`lastVerifiedStage` is the last stage without a gap before it, and `nextStage` the first that was not verified. A record never says that `nextStage` was reached. The stages are those of [attempts.py](../../tests/boot/attempts.py).

## What may be in it

- At most 12 lines of the console, each at most 200 characters: those that lead to the failure or to the end. What the test typed is left out.
- The digest of the whole transcript, which stays with the test.
- No home directory, workspace, user or computer name of the machine that ran the test, no hardware address, serial number or mail address, and no value after a word such as `password=` or `token=`. `redactions` counts what was taken out. A secret without such a word beside it is not recognised, so a test must not print one.

## Use it

```sh
python3 -B tests/boot/boot_diagnostic.py results/boot-uefi                                   # after boot_test.py --out results/boot-uefi
python3 -B tests/boot/boot_diagnostic.py --check results/boot-uefi/boot-diagnostic.json      # needs python-jsonschema
python3 -B scripts/record-evidence.py --check SYS-014
```

The [image workflow](../../.github/workflows/image-job.yml) makes and checks one for each boot test, and [live_system_test.py](../../tests/boot/live_system_test.py) makes them of a healthy start, of one without `/sys`, and of one whose console ends before the login.

A record is no verdict about a product: that needs a [receipt](../project/management/delivery/verification-receipts.md) and a reviewer.
