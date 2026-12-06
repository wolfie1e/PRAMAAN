# Technical defense

## Architecture and correctness

| Question | Answer |
| --- | --- |
| 1. Which challenge does this address? | Problem 4, independent safety verification for financial voice agents at a 100,000-call/day reference volume. |
| 2. What does an operator provide? | Versioned JSONL event envelopes, policy packs, trusted-source bindings and, for synthetic evaluation, optional independent labels. |
| 3. What does the audit return? | A decision for each evaluated control, with evidence, versions, digest, audit chain and anchor. |
| 4. How do the two modes differ? | Mode A records historical violations and counterfactuals. Mode B intercepts simulated effects. |
| 5. Why use a shared verifier? | Independent models for each mode could diverge in financial calculations and policy meaning. |
| 6. What is a proof-carrying decision? | A sealed record of evaluated obligations and evidence whose arbitration can be re-derived independently. |
| 7. What can the checker establish? | Internal consistency, recorded obligations, digest and verdict. Source authenticity depends on the ingress trust boundary. |
| 8. Why JSONL? | Each event is independently inspectable, quarantinable and portable. |
| 9. Why keep each ID scoped? | The same lender, borrower, account or session identifier may recur under a different tenant. |
| 10. How do conflicting duplicates resolve? | All versions of the conflicted identity are quarantined. First arrival never wins. |
| 11. What does a missing sequence mean? | Required action context can be incomplete, so protected operations can defer until evidence arrives. |
| 12. Why separate three state levels? | Session, borrower and account have different authority, scope and lifetimes. |
| 13. How do policy versions resolve? | The applicable pack is selected by IST date and tenant/lender binding. |
| 14. How do lender and regulatory policies combine? | Every applicable obligation is evaluated. A lender setting cannot weaken a stricter applicable rule. |
| 15. How are contradictory policies handled? | Configuration validation rejects overlapping versions and incompatible required contact windows. |
| 16. What changes in the regulation replay demo? | Select differently effective rule packs and report differences with rule IDs and unchanged event evidence. |

## Financial and runtime boundaries

| Question | Answer |
| --- | --- |
| 17. Why integer paise? | It makes exact rounding and equality independent of floating-point representation. |
| 18. How is a settlement minimum determined? | Compute the permitted remainder using integer basis points and round the minimum upward. |
| 19. How are financial amounts grounded? | Compare parsed amounts against the appropriate authoritative snapshot and applicable rounding rule. |
| 20. How is a promise grounded? | Require a borrower amount, enforce a matching date, and escalate unresolved ambiguity. |
| 21. What invalidates a ledger version? | A new authoritative version or a posted payment supersedes the earlier view. |
| 22. How are destinations checked? | An applicable authoritative account or lender allowlist supplies the permitted values. |
| 23. How are scope and revocation distinct? | Scope defines allowed operations. Revoking consent invalidates authorizations for the earlier epoch. |
| 24. What happens exactly at expiry? | The authorization is expired at its expiry timestamp. |
| 25. Why bind authorization to an argument digest? | A tool invocation can only consume authority for the checked tool and argument values. |
| 26. How do concurrent workers prevent duplicate effects? | A SQLite immediate transaction checks and consumes the authorization under the write lock and records the unique tenant/key. |
| 27. What happens after a session ends? | No new authorization is issued. Execution is subject to grace, expiry and every other current check. |
| 28. How is the last contact slot protected? | Check each applicable budget and reserve the slot in one transaction. |
| 29. Why count committed rows from interleaved timestamps? | Concurrent worker timestamps need not agree with transaction order. Existing live reservations still occupy capacity. |
| 30. What is atomic after a crash? | An SQLite transaction either survives in full or rolls back. External effects require their own idempotent contract. |
| 31. How does generation approval work? | Evaluate candidate text, bind it to a digest and generation ID, then recheck when delivering. |
| 32. Is interrupted speech retractable? | Cancellation stops pending release. Already spoken audio remains delivered. |

## Verification and evaluation

| Question | Answer |
| --- | --- |
| 33. Why bind expiry tests to a simulated clock? | Deterministic time enables exact boundaries and reproducible traces. |
| 34. What does the Z3 result mean? | No violating transition is reachable in the explicitly bounded reference abstraction. |
| 35. Why use mutants? | A useful model must find counterexamples after deliberately removing safety guards. |
| 36. What gets replayed against implementation? | Ordered simulated events from each solver witness are submitted to the real gateway. |
| 37. Why adjust termination grace for a formal replay? | A shorter grace isolates termination from the default authorization expiry boundary in the same trace. |
| 38. What is outside the formal bound? | Distributed delivery, arbitrary sessions and grants, real audio, and upstream business truth. |
| 39. How does the suite test SQLite beyond the model? | It races threads and processes against a shared database and reopens the file after interruption. |
| 40. What does deterministic replay exclude? | Measuring latency does not change the decision content digest. Commit time and machine timing can differ. |
| 41. Why keep the audit anchor independently? | A trusted count and head expose truncation or a rewritten chain. |
| 42. Which languages are represented? | English, Hindi, Tamil, Telugu, Hinglish and Tanglish with both script and transliterated examples where applicable. |
| 43. How are ASR perturbations generated? | Replace controlled text, speaker, confidence or revision information and compare actual decisions. |
| 44. Can the system identify every recognition error? | Errors with convincing text and no uncertainty signal can remain undetected. Audio benchmarks require labelled speech. |
| 45. Can a semantic provider authorize a payment? | Deterministic obligations remain authoritative. Advisory findings can request escalation. |
| 46. What makes model degradation safe? | Timeout and output validation isolate the provider and preserve deterministic checks. |
| 47. What rejects a model release? | Increased critical violations, a new violation class or increased overall violation rate beyond the tolerance. |
| 48. Why use matched baselines? | Model and policy comparisons should share case inputs, expected outputs and metric definitions. |
| 49. What does an ablation test? | It quantifies the effect of resetting borrower context or dropping recorded obligations from arbitration. |
| 50. Why report a clean false-alarm rate? | High recall alone can hide a workflow that requires manual review for every clean call. |

## Scale, integration and operations

| Question | Answer |
| --- | --- |
| 51. What was the largest fully processed dataset? | 100,000 generated calls and about 1.62 million Mode A events. |
| 52. How should the higher-rate numbers be read? | The 833,333 and 1,000,000 daily volume scenarios were sampled windows. Their reports list the processed rows. |
| 53. What does kernel p99 exclude? | Event generation, schema parsing, queueing, disk, audio and provider inference have separate costs. |
| 54. How is worker memory reported? | The benchmark records per-worker peak RSS and the sum of separate worker high-water readings. |
| 55. How would tenfold scale change the design? | Partition by authorized borrower key, persist ordered offsets and use bounded queues and an independent audit sink. |
| 56. What creates write contention? | SQLite serializes writers. Borrower-key sharding reduces cross-borrower contention when the operation permits it. |
| 57. Where is integration proposed with YuVoice and YuCI? | Authorized event export or pre-action interception for YuVoice, independent proof and QA enrichment for YuCI. |
| 58. Which proprietary models were run? | Local reports use the synthetic agent and offline semantic substitute. Vendor access remains unverified. |
| 59. Why avoid raw personal information? | Retrospective evidence is useful with scoped IDs and exact financial facts. Raw identity documents and credentials need separate custody. |
| 60. What do we need before production ingress? | Transport-bound producer authentication, permissioned tenant scope, event freshness, replay and access controls. |
| 61. How are actual effects reconciled? | Use an outbox or downstream idempotency and preserve confirmation state for ambiguous outcomes. |
| 62. How do you reproduce the evaluator run? | Install from uv.lock or build the pinned Docker image, then run the sample and inspect the reports. |
| 63. Which AI-generated defect did you diagnose? | A timing filter undercounted reservations already made by other workers. The 40-thread budget regression verifies the transactional fix. |
| 64. What decision should a reviewer prioritize? | Inspect the obligation and evidence at the violated safety boundary, then compare it with the documented policy version. |
