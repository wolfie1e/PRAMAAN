# Problem 4 — AI Voice Agent Safety & Invariant Verification

**Candidate Name** · S D Madhumitha  
**Institution & Roll Identifier** · Vellore Institute of Technology, Chennai · 23BCE5058  
**GitHub Repository Link** · [wolfie1e/PRAMAAN](https://github.com/wolfie1e/PRAMAAN)  
**Target Commit Hash** · [`d31e25d625d960cbfda36de39ddc54c753572ac4`](https://github.com/wolfie1e/PRAMAAN/commit/d31e25d625d960cbfda36de39ddc54c753572ac4)

## 1. Problem Definition

Continuously audit financial voice agents at a target scale of 100,000 calls per day. For each action, determine whether the agent had the identity, consent, and account evidence required by the policy in force at that moment. Flag unsafe disclosures, inaccurate financial claims, and unauthorized actions with enough evidence for a reviewer to reproduce the decision.

## 2. Solution Approach with Use Case

1. An operator loads a call-event export or runs the supplied synthetic sample.
2. PRAMAAN validates and orders events, reconstructs the call, and selects the applicable lender and regulatory rules.
3. Mode A flags recorded actions and shows what the policy would have decided. The simulated Mode B gateway checks proposed speech and tool actions before approval.
4. The operator opens a finding, checks the rule and source timeline, then replays a scenario to confirm the behavior.

For example, a verified borrower can hear a balance supported by the ledger. A subsequent payment invalidates the old snapshot, so the gateway defers the next balance claim until fresh evidence arrives. The delay prevents an inaccurate disclosure.

## 3. User Interface Design

The local website offers an audit summary, a searchable decision explorer, a scenario runner, and views for verification, policies, and benchmarks. An operator can expand an obligation to see its facts and cited events, compare expected and observed outcomes, or recheck the saved audit chain. The CLI and JSONL outputs support automated evaluation.

## 4. System Architecture & Technical Approach

Pydantic validates typed JSONL events and quarantines malformed or conflicting input. A heap merges ordered session streams while preserving sequence within each call. Dictionaries keyed by tenant, lender, borrower, account, or session provide direct access to scoped state. Money uses integer paise and ceiling-rounded minimum settlement amounts. Each rule yields an obligation. Arbitration applies Block, Defer, Escalate, then Allow in order of precedence. SQLite WAL transactions serialize contact reservations and single-use authorization. A separate certificate checker rederives the verdict from recorded obligations and checks its digest.

## 5. Invariants, Concurrency & Edge Conditions

Protected disclosure requires verified identity. Financial claims require a current, account-scoped ledger snapshot. Consent revocation invalidates dependent authorizations. Restricted tool execution consumes a matching authorization once, and concurrent contact attempts cannot exceed the budget. Tests cover out-of-order events, duplicate execution, interrupted speech, provider timeouts, and concurrent reservations. A bounded six-step Z3 model found no reference violation within its scope. Gateway replay blocked all 11 counterexamples generated from weakened authorization rules.

## 6. Empirical Benchmarks & Performance Metrics

The full Mode A run used Windows 11, Python 3.12.12, four worker processes, an AMD64 host with 16 logical CPUs and 64,709 MiB RAM, seed 47, and a configured 15% fault injection rate. It processed 100,000 synthetic calls and 1,624,278 events in 353.04 seconds (4,600.9 events/s). Kernel p50/p95/p99 were 0.262/2.073/3.494 ms. Maximum worker RSS was 46.30 MiB. Each call used fresh engine state. The run excluded audit disk I/O, speech inference, and shared-borrower contention.

The 2,000-call sample detected 265/265 injected faults and flagged zero clean sessions. All 9,599 certificates verified and all 20 scenarios passed. Docker build and sample execution took 124.74 seconds with base images already present.

## 7. Trade-Off Analysis & Scalability Limits

Batch sequencing spends memory to recover deterministic order. SQLite gives atomic local decisions, with one writer limiting concurrent reservations and authorization updates. At 10× scale, partition by tenant, lender, and borrower to keep related events together. Use bounded queues, durable offsets and state checkpoints, a separate audit writer, and downstream idempotency keys for external actions. The 833,333- and 1,000,000-call/day workloads were sampled. Sustained ingestion and shared-borrower contention remain unmeasured at those volumes.

## 8. AI Assistance Audit Log

Claude Opus 5.5 and OpenAI Codex assisted with implementation and verification. Claude's initial contact-budget query excluded reservations with timestamps later than the current worker's timestamp. A 40-thread test accepted 10 reservations against a limit of 3. Counting all active reservations within the policy period inside the same SQLite write transaction fixed the undercount. The regression test requires exactly 3 successes. [AI assistance log](docs/AI_ASSISTANCE_LOG.md)
