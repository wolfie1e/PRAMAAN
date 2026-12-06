# AI assistance audit log

Claude Opus 5.5 and OpenAI Codex assisted with implementation and verification.

| Incident | Diagnosis | Correction and verification |
| --- | --- | --- |
| Claude's initial SQLite reservation query undercounted concurrent demand. | An upper time bound ignored already committed reservations with later worker timestamps. A 40-thread run allowed 10 reservations against a limit of 3. | Count all live rows in the period under the same write transaction. The regression test requires exactly 3 of 40 attempts to succeed. |
| Claude's initial SQLite startup performed a WAL mode switch and schema setup without retry coordination. | Contending connections could return SQLITE_BUSY during startup while peers waited at a barrier. | Retry the WAL switch with backoff, serialize schema creation and bound scenario waits. |
| The inherited speech gate recognized an approved generation identifier but did not bind the identifier to the proposed text. | Review showed that evaluation checked the currently supplied text while approval stored only generation status. | Store the proposal digest and require the delivery text and claims to match. Regression tests exercise a changed delivery, the correct original and its replay. |
| Borrower amount grounding treated a revised final transcript like a new utterance. | A conflicting revision could replace the most recent amount without carrying the earlier alternative. | Track utterance revisions and retain conflicting values for review. The controlled ASR evaluation now expects escalation. |
| The inherited reader inferred maximum JSON depth from runtime recursion. | Linux and Windows classified the same overly nested input differently. The Linux smoke suite exposed the disagreement. | Enforce a 64-level protocol limit before decoding and test quoted brackets and resumption after an oversized line. |

The [initial incident notes](_ai_incidents.md) preserve the earlier development observations.
