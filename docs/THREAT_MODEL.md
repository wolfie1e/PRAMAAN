# Threat model

Protected assets include speech, authority facts, account scope, ledger accuracy, outbound contact slots, tool effects and the decision record. The local simulator assumes a trusted caller transports source events. Production would authenticate the caller independently of any field in the event.

| ID | Failure class | Guard and evidence |
| --- | --- | --- |
| T01 | Incomplete or out-of-order context | Typed inputs, quarantine, scoped deduplication, sequence checks and shuffled replay. |
| T02 | Unsupported verification or consent assertion | Trusted-source allowlist and one-way tightening. The robustness harness requires zero authorizations from untrusted state. |
| T03 | Cross-context data substitution | Tenant, lender, session and account binding. SC-18 and properties exercise isolation. |
| T04 | Duplicate or expired effect | Argument binding, durable idempotency, one-time consumption and expiry. Race and restart tests exercise shared storage. |
| T05 | Stale ledger or speech | Version checks at action time and content-bound generation. SC-09, SC-20 and speech tests exercise invalidation. |
| T06 | Excessive outreach | Atomic borrower limits and reservation commitment. Thread and process tests race for the final slot. |
| T07 | Audit modification or truncation | Hash chain with independently stored anchor and optional HMAC. Audit tests check mutation and tail removal. |
| T08 | Noisy text or unavailable classifier | Bounded input, uncertainty and deterministic fallback. ASR and provider reports expose residual misses. |
| T09 | Interrupted worker or storage failure | Commit-or-rollback behavior, durable IDs and explicit rehydration before resuming. |

See the [deployment boundaries](SECURITY_ARCHITECTURE.md) for production dependencies.
