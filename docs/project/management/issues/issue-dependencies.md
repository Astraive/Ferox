# Issue dependencies

A parent expresses ownership. A dependency expresses execution order. A related link provides context. Only explicit hard prerequisites stop work.

| Relationship | Example | Operational rule |
| --- | --- | --- |
| Parent → child | FND-EPIC → FND-001 | Keep one accountable parent. Use native sub-issues when available and retain stable IDs in prose. |
| Depends on | FQA-F0 depends on FND-001, FND-002 and FND-003 | Verify each decision record before passing the gate. |
| Unblocks | FND-003 unblocks FQA-F0 | Record the inverse relation, not a second hard edge in the opposite direction. |
| Related | FND-001 is related to FND-002 | Coordinate the image and test matrix without serializing independent research. |

## Before marking Ready

1. Resolve each blocker to the correct repository, stable ID and published issue URL. If unpublished, keep the ID and explicitly say “not published.” Never invent an issue number.
2. Check for self-links, missing records and dependency cycles. Exclude parent links from the hard graph. Do not make a gate a prerequisite for its own sign-off inputs.
3. Check the actual accepted revision, target and contract. A status change in a different repository does not demonstrate compatibility on the Ferox host.
4. Record the owner role and exact condition that removes the block. Use a native blocked-by relationship where available; otherwise keep an explicit linked list in the issue body.

## External contracts

For a package transaction, Ferox owns host consent, update coordination and recovery. Reference the upstream versioned interface and its evidence; keep adapter implementation in the owning repository. Use a fully qualified link, supported revision range and a local compatibility check. For example: “A supported plan format is available; previewing it performs no host writes.” An upstream release alone is not the local check.

Record alternatives when an optional integration is absent. A missing graphical extension need not block a terminal-only image; it blocks only the acceptance rows that require it. See [ownership boundaries](../../../architecture/ecosystem-architecture.md#boundaries).
