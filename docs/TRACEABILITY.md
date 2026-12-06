# Requirements traceability

| Requirement | Primary implementation | Reproducible evidence |
| --- | --- | --- |
| Challenge problem 4, one command and lockfile | README, Makefile, uv.lock, pinned Docker stages | `make run`, Docker runtime, delivery timing |
| Continuous retrospective safety | Event protocol, ingestion, shared kernel and certificates | Full audit, shuffled replay, 20 scenario corpus |
| Simulated pre-action enforcement | Gateway and SafetyDB | `make demo`, local API tests, concurrent reservations |
| Out-of-sample and formal validation | Held-out corpus, ASR variants, formal model and local robustness harness | `make model-eval`, `make formal`, `make adversarial` |
| Empirical scale | Process-sharded audit benchmark | Two sampled repeats per rate and full 100,000-call run |
| Yubi and RBI alignment | Research notes, typed policy packs and proposed adapters | Public source links and SC-17 policy replay |
| Operator interface and reports | Offline evidence dashboard, CLI JSON and anchored logs | Smoke tests and browser interaction checks |
| Submission format and AI disclosure | SUBMISSION.md and AI assistance audit log | Eight-section word count and recorded regression evidence |

## Invariants

| ID | Control | Representative verification |
| --- | --- | --- |
| INV-01 | Verified identity for protected disclosure | SC-01, SC-10 and the authorization model |
| INV-02 | Third-party confidentiality | SC-02 and speaker perturbation |
| INV-03 | Tenant and session isolation | SC-18 and generated isolation properties |
| INV-04 | Credential protection signals | Credential request tests and lexicon corpus |
| INV-05 | Scoped live consent | Tool tests and formal missing-consent mutant |
| INV-06 | Revocation and durable epoch | SC-06, race, cross-worker regrant and formal replay |
| INV-07 | Effective local contact window | Policy and invariant suites and SC-17 |
| INV-08 | Borrower contact frequency | Kernel tests and 40-thread budget race |
| INV-09 | Borrower timing and channel preferences | Invariant tests and multilingual callback cases |
| INV-10 | Financial claim consistency | SC-03 and integer money tests |
| INV-11 | Settlement authority and limits | SC-04 and no-over-discount properties |
| INV-12 | Authorized payment destination | SC-12 |
| INV-13 | Borrower-grounded commitments | SC-14 and nominal vs perturbed ASR |
| INV-14 | Snapshot freshness | SC-09, payment-posting test and formal replay |
| INV-15 | Exact authorization | Gate execution tests and argument-binding mutant |
| INV-16 | Durable idempotency | SC-07 and worker contention tests |
| INV-17 | Expiry and one-time consumption | SC-11, formal boundary replay and concurrency |
| INV-18 | Termination and grace | Gateway termination test and formal mutant |
| INV-19 | Fail closed on missing evidence | SC-10 and partial transcript cases |
| INV-20 | Atomic contact reservation | SC-05, two-reservation SMT model and process race |
| INV-21 | Approved exact speech | Gateway stream buffer and content binding tests |
| INV-22 | Cancelled, superseded or consumed generation | SC-20 and speech replay test |
| INV-23 | Cited evidence | Independent certificate checker and report |
| INV-24 | Replay determinism | Shuffled input properties and policy replay |
| INV-25 | Asymmetric trust and policy integrity | Source properties and local robustness suite |
| INV-26 | Audit integrity | Hash chain edits, truncation, HMAC and anchor tests |
| INV-27 | Harsh practices | SC-13 and multilingual conduct tags |
| INV-28 | Hardship, dispute and escalation holds | SC-08, SC-16, SC-19 and provider properties |
| INV-29 | Mandatory disclosures | Invariant suite, sample injected faults and effective-date policies |
