# PRAMAAN engineering delivery report

PRAMAAN implements Yubi Challenge Problem 4. The offline audit and simulated enforcement share an effective-dated policy kernel. Decisions carry tenant-scoped evidence, verification obligations, policy and ledger versions, and a digest. The simulator adds transactional checks for contact, authorization, idempotency and freshness. [Evaluator instructions](../README.md) · [Requirements traceability](TRACEABILITY.md)

## Challenge requirements

| Requirement | Evidence |
| --- | --- |
| Official repository layout | README, [SUBMISSION.md](../SUBMISSION.md), Dockerfile, src, tests and a frozen uv lockfile |
| One-command sample run within three minutes | `make run` in 68.25 seconds on Windows, including uv sync with populated dependencies. A clean Docker build plus fresh sample generation and run took 124.74 seconds with pinned base images already present. |
| Invariant verification | Twenty scenarios, generated properties, concurrent SQLite tests, formal mutation traces and a separately checked audit chain |
| Generalization | Unseen generated sequences, 48 held-out multilingual items and 12 text-level ASR perturbations |
| Engineering defense | Architecture decisions, [64 defense questions](TECHNICAL_DEFENSE.md), threat and security boundaries, public product research |
| Technical report | Eight required sections with a verified count below 800 words |
| Candidate metadata | The workspace has an unborn `main` branch and no remote. Candidate identity, institution and roll number, authorized URL and frozen SHA are pending. Supply the SHA in the external submission record to avoid a self-reference. |

## Audit and verification evidence

| Check | Result and reproduction |
| --- | --- |
| Default sample | Seed 7, 2,000 synthetic calls, 32,541 parsed events and 9,599 independently checked certificates with zero failures. The audit log was about 30.4 MB. Run `make run`. |
| Automated tests | 171 passed on Windows and 171 passed in the Linux Docker test stage. Coverage.py reported 88.17% with branch measurement on Windows. Ruff lint and format, mypy and the uv lockfile check passed. See `reports/pytest-final.log`, `reports/docker-test-final.log` and `reports/coverage-final.json`. |
| Mandatory scenarios | 20/20 passed, including concurrent outreach, stale ledger and interrupted speech. See `reports/report.json`. |
| Replay | 9,599 decisions reproduced under three complete input shuffles. The December-to-January what-if changed 90 decisions. Run `make replay`. |
| Formal | Six steps, one session/account and one authorization. Reference UNSAT for a safety violation. All 11 weakened authorization rules generated traces blocked by the real gateway. The contact model exposed stale-count oversubscription. Run `make formal`. |
| Adversarial | 21/21 passed across local malformed input, authority, storage rollback and restart, replay and provider failure. Run `make adversarial`. |
| Multilingual | 48 held-out items across six language groups. Hybrid micro F1 0.7273. Twelve controlled ASR comparisons matched expected decisions. Run `make model-eval`. |
| Release gate | On 300 matched calls, the synthetic v2 candidate was rejected. The v1 self-control was accepted. The candidate introduced critical identity and settlement regressions. See SC-15. |
| Browser | Evidence search and expandable details passed in Chromium. The dashboard fit a 390-pixel viewport without page-level horizontal overflow. |

The sample detected all 265 injected fault labels with zero clean-call false alarms. These figures describe the labelled generator workload. The policy baselines shared 46 labelled counterfactual checkpoints. Detection F1 was 0.1333 for keywords, 0.0690 for stateless rules, 0.1935 for semantic-only, 0.9630 for conversation-only and 1.0000 for the full verifier. Removing financial obligations reduced F1 to 0.7826. Removing the idempotency obligation alone did not change aggregate F1 in this small comparison, where other obligations can still refuse an operation. Dedicated contention tests cover idempotency independently.

## Performance and scale

Windows 11, Python 3.12.12, 16 logical CPUs, 64 GiB installed RAM, four worker processes. Modes use the same seeded generator with a 15% configured fault probability. The benchmark measures generated events, validation, ordering, Mode A verification and sampled certificates. Disk I/O, speech providers, external actions and cross-shard borrower contention have separate costs.

| Daily volume model | Calls processed | Measured throughput | Kernel p99 |
| --- | ---: | ---: | ---: |
| 100,000, sampled | 2,000 per repeat | 3,890–4,749 events/s | 2.402–2.853 ms |
| 833,333, sampled | 4,000 per repeat | 4,681–8,263 events/s | 1.646–3.169 ms |
| 1,000,000, sampled | 6,000 per repeat | 4,853–5,062 events/s | 2.805–3.118 ms |
| 100,000, full run | 100,000, 1,624,278 events | 4,600.9 events/s in 353.04 s | 3.494 ms |

Reproduce the sampled runs with `make benchmark` and the full run with `uv run --frozen pramaan benchmark --full --volumes 100000`. Full-run kernel p50/p95/p99 was 0.262/2.073/3.494 ms. The maximum individual worker RSS was 46.30 MiB. Worker CPU totalled 1,115.72 CPU-seconds, or 3.16 cores across wall time. No generated events were quarantined and all 2,391 sampled certificates checked. A planning assumption of 50 events/call puts the 100,000-call average at 57.87 events/s. Real peak requirements should use observed arrival and session distributions.

Audit serialization and disk writes lower end-to-end throughput relative to the in-memory benchmark. The gateway's single SQLite writer and hot borrower contact updates need separate contention sizing. A 10× design would use tenant/borrower partitioning, bounded queues, persisted offsets, immutable policy snapshots, and a separate audit sink. Segregate telephony/model latency from kernel latency at the metric boundaries.

## Integration and limitations

The code is an independent challenge implementation. Public research identifies plausible integration roles for YuVoice, YuCI, YuBuild, Spocto X and YuCollect. The adapters, licensed model access and live data boundaries are proposals. The speech buffer and ASR perturbations are text simulations. Queue saturation, live provider latency, and complete 833,333- and 1,000,000-call runs remain outside the measured evidence. [Yubi ecosystem research](YUBI_ECOSYSTEM_RESEARCH.md) · [Model access](PROPRIETARY_MODEL_ACCESS.md) · [Integration architecture](YUBI_INTEGRATION_ARCHITECTURE.md)

Claude's reservation-query and WAL startup defects, approval content binding and transcript revision handling are recorded with their fixes in the [AI assistance audit log](AI_ASSISTANCE_LOG.md). The [security architecture](SECURITY_ARCHITECTURE.md) records the local trust assumptions and dependencies for production use.
