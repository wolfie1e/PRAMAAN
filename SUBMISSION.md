# Problem 4 — AI Voice Agent Safety & Invariant Verification

**Candidate Name** · S D Madhumitha  
**Institution & Roll Identifier** · Vellore Institute of Technology, Chennai · 23BCE5058  
**GitHub Repository Link** · [wolfie1e/PRAMAAN](https://github.com/wolfie1e/PRAMAAN)  
**Target Commit Hash** · Submit the full SHA of the final GitHub commit to the campus coordinator after this file is committed.

## 1. Problem Definition

Financial voice agents handle sensitive disclosures, repayments, outbound contact and commitments. A safety system must reconstruct what the agent knew at each action and independently verify identity, consent, financial truth and policy at the 100,000-call/day challenge scale.

## 2. Solution Approach with Usecase

1. Ingest a versioned event export. Quarantine malformed or conflicting events and reconstruct causal context.
2. Resolve policy by lender and effective date. Evaluate each action against scoped session, borrower and account state.
3. Audit observed activity in Mode A. In simulated Mode B, require approval before protected speech or tool actions.
4. Give operators an anchored trail of obligations, reasons and evidence. Replay the same events when investigating a policy or agent release.

A verified borrower can receive a ledger-grounded balance. A later payment supersedes the snapshot and forces fresh evidence before the next restricted action.

## 3. User Interface Design

The offline evidence dashboard shows scenario outcomes, invariant counts, release-gate results and searchable decision details. The CLI and JSONL artifacts support automated evaluation.

## 4. System Architecture & Technical Approach

Python and Pydantic normalize typed JSONL. Heap sequencing preserves causal order, with scope keys separating borrowers and lenders. Policies combine typed rule obligations and versioned lender and regulator packs. Money uses integer paise and ceiling-rounded settlement floors. SQLite WAL immediate transactions serialize durable contact, authorization and idempotency decisions. An independent checker verifies canonical digests and re-derives arbitration.

## 5. Invariants, Concurrency & Edge Conditions

Controls cover verified disclosure, freshness, consent revocation, one-use authorization, bounded contact and approval of the exact delivered generation. Tests exercise concurrent reservations, duplicate execution, conflicting evidence, interruption and provider degradation. A six-step SMT abstraction finds no reference violation and generates 11 weakened-rule counterexamples, all blocked by gateway replay.

## 6. Empirical Benchmarks & Performance Metrics

The 2,000-call sample produced 32,541 events and 9,599 valid certificates. All 20 scenarios passed. With pinned base images present, a clean Docker build and run took 124.74 seconds. Four Python 3.12.12 workers on a 16-logical-CPU Windows host processed 100,000 seeded synthetic calls and 1,624,278 events in 353.04 seconds, at 4,600.9 events/s. Kernel p99 was 3.494 ms and the highest worker RSS was 46.30 MiB. The throughput run measured generation, schema, sequencing and auditing in memory.

## 7. Trade-Off Analysis & Scalability Limits

SQLite contention and audit I/O limit a shared writer. Independent borrower workloads partition well. At tenfold scale, key-partitioned streams with bounded queues and durable offsets would isolate workers. External actions require downstream idempotency and reconciliation. The 833,333- and 1,000,000-call/day cases used sampled windows. The multilingual and ASR results come from synthetic text and simulated agents.

## 8. AI Assistance Audit Log

Claude Opus 5.5 and OpenAI Codex assisted. Claude's initial budget query ignored reservations with timestamps later than the caller's timestamp, allowing 10 reservations against a limit of 3 in a 40-thread run. The transaction now counts all live reservations in the period, and the regression test requires exactly 3 successes. See the [AI assistance log](docs/AI_ASSISTANCE_LOG.md) for other incidents.
