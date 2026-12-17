# Identify what actually booted

This paper rubric answers [OSB-015 #29](https://github.com/Astraive/Ferox/issues/29).
A verified interactive shell proves a console worked in one session; it does
not identify the boot source or root. A completed installer does not prove
the installed disk restarted.

## Bind the result to one run

Use the [OSB-011 console checkpoint](define-the-minimum-proof-of-an-interactive-shell.md)
and [FND-002 boot and recovery matrix](boot-and-recovery-evidence-matrix.md).
For any later approved attempt, record the source commit, artifact digest,
target architecture, machine model, accelerator, firmware, console, procedure
and restart/session IDs. Keep the observed loader source and root identity
with their backing identity on that same run. Record the operator and
independent reviewer roles. Boot order, attachment list, screen text, and
a successful installer message are supporting context, not substitutes for
observing the selected device and root.

| Proposed classification | What would distinguish it |
| --- | --- |
| **Live prompt** | The observed firmware/loader path selected the identified read-only live ISO. The observed root is the nominated live overlay backed by that ISO; a positioned target disk does not change this provenance. |
| **Post-install login** | A distinct restart is recorded after installation, the live ISO is detached, and both the observed boot device and observed root match the installer record's exact disposable target disk and root identity. The fresh serial checkpoint belongs to this restart. |
| **Unproven origin** | A complete or incomplete prompt cannot supply missing loader/source, session, or root proof. Withhold the origin verdict; don't silently turn it into a live or installed success. |

If a reboot still demonstrably selected the ISO and uses its backed live root,
classify the observation as **live** and reject the installed-boot claim,
even when an install target and a responsive shell are present. If the ISO
is still attached but the observed source is the disk, the required detached
retest remains unproven under this rubric. Do not infer installer failure,
restore success, user-data preservation, a hardware result, or support.
Apply FND-002's attempted/not-run verdict rules separately to any real
approved test.

## Reproduce the paper classifications

The [fixture](examples/osb-015.json) pins the matrix to
`3ec59500bfb7ba55fa32f438eebaa727ab975e8a` and the console checkpoint to
`36c5fec8bd5937682065e81827759c0e7b21289b`. Every media, root, and
run name is fabricated. The replay is test-only and reads no device state:

```sh
python3 -B -m unittest discover -s tests/verification -p test_boot_provenance.py -v
```

| Case | Paper result and first differing observation |
| --- | --- |
| `live-reference` | Live provenance supports the live claim: optical source and live backing identities match. |
| `installed-reference` | Installed provenance supports the installed claim: the ISO is detached and a new run selects the recorded disk with the exact installed root. |
| `iso-retained` | The same fabricated install record and complete checkpoint are present, but the selected source is optical and the root is backed by the ISO. The installed claim is rejected. |
| `root-unconfirmed` | A new run selects the intended disk, but the root identity is missing. The installed claim remains unproven. |

The reference ISO route is useful for a live check, but it permits false
installed credit when evidence relies on a prompt or install history. A
distinct restart and detached ISO avoid that ambiguity at the cost of a
separate receipt. An independent planning reviewer should record the tested
revision, verdict per case, and dated recommendation or hold. The project
owner remains responsible for the scope decision. Actual Ferox boot,
installation, recovery, and hardware evidence are all **Not run**.
