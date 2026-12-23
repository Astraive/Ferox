# Firmware eligibility and fixture availability

**Paper study for [OSB-010](https://github.com/Astraive/Ferox/issues/21).**
The two rows below are proposed requirements for the first guest, not adopted
targets. This study does not build or boot an image, approve a firmware or
accelerator, or make a physical device, installer, or recovery claim.

## Reviewed inputs

- [OSB-009 guest tuple study](select-a-first-guest-architecture-using-available-evidence.md)
  at `6892556823ea4cd11fa3f941b72abeb086a007e9`
  ([independent comparison](https://github.com/Astraive/Ferox/issues/18#issuecomment-7786549325)).
  It proposes x86_64 on x86_64 under QEMU, with a BIOS reference route.
  It does not waive UEFI. A compiler-only target was held, not proposed.
- [FND-002 boot and recovery matrix](boot-and-recovery-evidence-matrix.md)
  at `3ec59500bfb7ba55fa32f438eebaa727ab975e8a`
  ([independent review](https://github.com/Astraive/Ferox/pull/181#pullrequestreview-6380979080)).
  It keeps BIOS and ordinary UEFI separate and calls unavailable equipment
  **Not run**, not an approved exclusion.

## Eligibility grid

The only proposed architecture tuple is an x86_64 builder and x86_64 guest.
The two firmware rows are for read-only optical media with a local serial
checkpoint on the identified Ferox ISO. Each row carries its own emulator,
firmware, machine, and console identity; even use of the same artifact would
not make their evidence interchangeable.

| Candidate row | Scope disposition and inclusion reason | Fixture identity required for a run | Actual Ferox evidence |
| --- | --- | --- | --- |
| `BOOT-BIOS-TCG` | **Proposed required.** This is the concrete legacy firmware route in OSB-009; it exercises the optical BIOS loader, which is not the UEFI loader. | OSB-009 pins QEMU 10.0.13, `pc-i440fx-10.0`, TCG and a SeaBIOS image digest; the VM verifier must recheck those pins in the runner along with `ttyS0,115200n8`. | **Not run.** A pinned lab inventory does not supply an approved Ferox ISO, a matching run or an interactive receipt. |
| `BOOT-UEFI-TCG` | **Proposed required.** FND-002 has a distinct ordinary UEFI optical loader row; the BIOS route neither satisfies nor excludes it. | Pin the exact QEMU machine, OVMF code and fresh variable-store template digests, with Secure Boot explicitly off, and establish the serial mapping before any run. This study takes no position on the final machine or OVMF package. | **Not run.** The approved tuple, exact firmware pair and Ferox ISO receipt are not established here. |

The exclusions column is represented by the scope disposition: neither of
these two rows has a reviewed exclusion. The compiler-only contrast from
OSB-009 does not define another eligible guest tuple; keep it as a separate
architecture hold until a matching boot route is shown. Secure Boot,
accelerated evidence, physical media and devices, installation and restore
are not examined by this optical TCG study. That scope limit does not grant
those targets an exclusion from a different gate.

## Paper comparison

| Case | Modeled inventory | Planning verdict |
| --- | --- | --- |
| Reference | Assume the two eligible fixture sets are on the runner and match their hypothetical pins. No run takes place. | Retain both proposed required rows with separate reasons. Each is pending its other run gates; both actual verdicts remain **Not run**. |
| Ordinary UEFI fixture removed | Start from the reference inputs and remove only the OVMF code and variable-store fixture pair. | BIOS is unchanged. Ordinary UEFI remains proposed required and **Not run (fixture unavailable)**; no waiver and no substitute BIOS receipt. |

Run this reproduction from the repository root. The
[synthetic fixture](examples/osb-010.json) changes inventory only; it
does not represent an OVMF binary, a measured run or actual availability.
A partial pair and a wrong code pin are additional controls.

```python
import json
from pathlib import Path

root = Path("docs/architecture/target-contract")
study = json.loads((root / "examples/osb-010.json").read_text(encoding="utf-8"))
guest = json.loads((root / "examples/osb-009.json").read_text(encoding="utf-8"))
assert study["synthetic"] and study["bootAttempted"] is False
assert study["guestArchitecture"] == guest["boot"]["target"]
rows = study["rows"]
assert set(rows) == {"BOOT-BIOS-TCG", "BOOT-UEFI-TCG"}
assert set(rows["BOOT-UEFI-TCG"]["fixtureParts"]) == {"ovmfCode", "ovmfVars"}
assert {case["id"] for case in study["cases"]} == {
    "reference", "ovmf-pair-removed", "ovmf-vars-removed", "ovmf-code-mismatch"
}
for case in study["cases"]:
    inventory = study["referenceInventory"] | case["changes"]
    expected = case["expectedFixtureStatus"]
    assert set(expected) == set(rows)
    for row_id, row in rows.items():
        assert row["eligibility"] == "proposed-required" and row["inclusionReason"]
        statuses = [inventory[part] for part in row["fixtureParts"]]
        assert statuses and set(statuses) <= {"assumed-pin-match", "missing", "wrong-pin"}
        fixture_status = (
            "missing-fixture" if "missing" in statuses else
            "fixture-mismatch" if "wrong-pin" in statuses else
            "assumed-available"
        )
        assert fixture_status == expected[row_id], (case["id"], row_id, fixture_status)
        print(case["id"], row_id, row["eligibility"], fixture_status, "Not run")
```

The two routes add one firmware fixture and one independent receipt, but
collapsing them would hide an unexercised loader. The VM verifier owns the
fixture inventory and can resume a missing row by restoring and verifying
the exact pair. The project owner still owns target adoption or a reviewed
scope exclusion; the paper reviewer records exact revisions and a separate
verdict for each case. An independent reviewer approved this study on
17 December 2026 ([record](https://github.com/Astraive/Ferox/issues/21#issuecomment-7807470354)).
The [matrix](boot-and-recovery-evidence-matrix.md#f1-targets) has since
named the same two kinds of firmware with KVM for F1. No F0 acceptance is implied.
