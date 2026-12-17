# Checkpoint and timeout policy for the first serial boot row

Paper study for [OSB-013](https://github.com/Astraive/Ferox/issues/28).
This is a proposed observation policy, not approval to run a VM or a promise
of how quickly Ferox boots. No Ferox image was built or booted for this study.

## Review inputs and evidence row

| Pin | What it contributes |
| --- | --- |
| [OSB-010](https://github.com/Astraive/Ferox/issues/21) at `bd30cf84f6db54f4b848485b4878e8c336ef3d4a` | Keep the required BIOS optical and ordinary UEFI optical rows distinct; an unavailable fixture does not waive its row. |
| [OSB-011](https://github.com/Astraive/Ferox/issues/22) at `36c5fec8bd5937682065e81827759c0e7b21289b` | Capture an RX shell prompt, TX run-bound challenge, and distinct exact RX response in that order on the same console and session before the stop. |
| [FND-002](https://github.com/Astraive/Ferox/issues/6) at `3ec59500bfb7ba55fa32f438eebaa727ab975e8a` | Pin the target, stop and artifact before any run; keep the actual evidence verdict separate from this exercise. |

Proposed row: `BOOT-BIOS-TCG`; x86_64 Linux host and x86_64 headless guest,
QEMU 10.0.13, `pc-i440fx-10.0`, TCG, SeaBIOS
(`fc6d2ea888862e6b26d53fb877ab712324726eb8f44eb6baf076c64a31f1c3fb`),
read-only virtual optical drive, `ttyS0,115200n8`; owner **VM verifier**.
An actual run needs the exact source revision, input-manifest and ISO
SHA-256, emulator and firmware verification, declared console ID, unique run
and session IDs, operator, observation budgets and stop procedure. The paper
cases use a single fictitious ISO identity and no real artifact digest.
Ordinary UEFI, acceleration, installation, recovery and physical hardware
need their own rows and receipts.

## Observation and stopping rules

1. Start one monotonic timer at VM launch. Pin a total observation budget
   and a maximum wait for each next checkpoint before launch. Measure the
   stage wait from launch or the last newly verified checkpoint. The next
   cutoff is the earlier of the total deadline and that stage deadline; reaching
   either stops observation before another event can qualify. Neither
   repeated output nor a newly reached stage moves the total deadline.
2. Capture the ordered checkpoints: firmware enters the declared optical
   route, first affirmative live-userspace observation, login prompt, shell
   prompt after login, transmitted challenge, and exact response. The first
   checkpoints explain progress; only the full prompt/challenge/response
   proves interactivity. Use one declared console and session throughout.
   Out-of-order, duplicate, echoed, stale or cross-session lines do not count
   as progress. Record an early capture loss or operator stop explicitly;
   don't infer later events or reset either clock in the same receipt.
3. At completion or stop, retain the last verified checkpoint and its
   timestamp, total elapsed time, next missing observation if any, applicable
   deadline and rationale, plus a sanitized trace binding observations to
   identity and direction. Save any cutoff receipt before stopping the
   disposable attempt; a rerun uses fresh identifiers and a nonce.
4. A trace stopped without the interactive response is **Inconclusive** for
   the paper observation, never a boot pass. For an approved real run whose
   required evidence was not obtained, FND-002 still classifies its row as
   **Fail** with the missing proof and stop reason. An unattempted row, including
   the real Ferox row here, remains **Not run**. Even a complete synthetic
   checkpoint says nothing about an actual boot.

## Ownership and trade-offs

A per-stage limit makes a stuck checkpoint actionable; a separate total cap
prevents progress or log noise from making the observation open-ended.
A shorter wait can cut off a slow guest that would later respond; a longer
one ties up the lab. Neither shows performance compliance. The VM verifier
proposes a budget with rationale for the exact target and supplies evidence.
The independent planning reviewer replays the cases and records a dated
decision or hold. The project owner still decides whether to adopt the
policy; a recommendation does not approve the row or sign off F0.
