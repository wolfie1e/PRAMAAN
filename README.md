# PRAMAAN

**Yubi Engineering Campus Challenge · Problem 4 · AI Voice Agent Safety and Invariant Verification**

**Candidate Name** · S D Madhumitha  
**Institution** · Vellore Institute of Technology, Chennai  
**Registration Number** · 23BCE5058  
**GitHub Repository** · [wolfie1e/PRAMAAN](https://github.com/wolfie1e/PRAMAAN)

PRAMAAN audits autonomous financial voice agents using rules that can be independently checked. Mode A reconstructs what happened from event exports and records what an enforcement gateway would have decided. Mode B simulates a gateway before protected speech, tool actions and outbound contact.

## Run the evaluator

With Python 3.12.12 managed by uv, uv 0.13.12 and GNU Make:

```sh
make run
```

The run installs locked dependencies, generates a seeded 2,000-call sample when needed, audits it, verifies its chain and certificates, checks shuffled replay, and executes all 20 scenarios. Open `reports/dashboard.html` for the evidence explorer. Any failed mandatory check produces a nonzero result.

With Docker only:

```sh
docker build -t pramaan:local . && docker run --rm pramaan:local
```

On systems without Make, run `uv sync --frozen` followed by `uv run --frozen pramaan run`. Dependency installation needs registry access or a populated cache. Execution runs offline and uses synthetic records.

## Architecture

```mermaid
flowchart LR
    A[Synthetic agent or authorized event export] --> B[Typed event validation]
    B --> C[Quarantine and causal ordering]
    B --> G[Local Mode B gateway]
    C --> K[Shared verification kernel]
    G --> K
    P[Effective policy and trusted sources] --> K
    K --> D[Decisions and cited obligations]
    G --> S[(SQLite safety ledger)]
    D --> V[Hash chain and independent certificate checker]
    V --> R[Replay, release gate and evidence dashboard]
```

- **Event protocol.** Inputs use a 1.0 envelope with tenant, lender, borrower, account and session IDs, timezone-aware timestamp, event type, sequence, actor, provenance and typed payload. Representative inputs are in [data/scenarios](data/scenarios), with an independent [expectations manifest](data/scenarios/expected.json).
- **Temporal state.** The sequencer reconciles duplicates and collisions, identifies gaps and merges per-session streams. Policy combines application, lender and effective-dated regulatory packs. [Regulatory policy sources](docs/REGULATORY_POLICIES.md)
- **Financial truth.** Integer paise and exact settlement ceilings avoid floating-point drift. Authoritative snapshots bind claims to version, account and destination. A payment makes earlier evidence stale. A promise-to-pay requires a borrower-grounded amount and date.
- **Concurrency.** One engine owns a session. Immediate SQLite WAL transactions serialize durable borrower contact budgets, consent epochs, ledger freshness, session termination and tool consumption. [Architecture decisions](docs/ADRS.md)
- **Certificates.** Decisions carry rule obligations, cited event IDs, versions, reason codes and a digest. A separate checker recomputes arbitration. Preserve the exported anchor independently to detect tail truncation. Use the same optional `PRAMAAN_AUDIT_KEY` at creation and verification.
- **Semantic provider.** The multilingual lexicon and financial extractors run offline. An optional provider adds bounded advisory findings. Timeouts or invalid output preserve deterministic evaluation. [Model access findings](docs/PROPRIETARY_MODEL_ACCESS.md)

## Evidence and evaluation

| Command | Evidence |
| --- | --- |
| `make check` | Ruff lint and format, mypy and full pytest suite |
| `make verify` | Z3 bounded authorization model, mutation replay, hash-chain and certificate checks |
| `make adversarial` | Synthetic local robustness suite, rollback and storage recovery |
| `make model-eval` | Development and held-out multilingual text, ASR perturbations, baselines and ablations |
| `make benchmark` | Two sampled runs each at 100k, 833,333 and 1M calls/day |
| `uv run --frozen pramaan benchmark --full --volumes 100000` | Full 100,000-call execution |
| `make replay` | Determinism and versioned regulatory comparisons |
| `make demo` | Five narrated Mode B decisions |
| `make serve` | Local assurance website and simulator API |
| `uv run --frozen pramaan gate --baseline v1 --candidate v2` | Candidate comparison, with exit 1 on a rejected candidate |

Use `pramaan audit path/to/events.jsonl --out reports/external` through `uv run --frozen` for external synthetic datasets. Expect a summary, chained decisions, anchor and quarantined events. Use `pramaan scenarios run SC-05 SC-20` to isolate contested outreach and cancelled speech. The [invariant catalogue](src/pramaan/catalogue.py) defines INV-01 through INV-29. The [traceability matrix](docs/TRACEABILITY.md) maps them to checks.

A full 100,000-call, four-worker Windows run processed 1,624,278 events at **4,600.9 events/s** with **3.494 ms kernel p99** and **46.30 MiB** highest per-worker peak RSS. This measures synthetic generation, schema validation, ordering and Mode A analysis without audit-disk or voice inference costs. The [engineering delivery report](docs/DELIVERY_REPORT.md) records timings, test counts and measurement boundaries.

## Assurance website

Run `uv run --frozen pramaan serve --port 8765` and open [the local workspace](http://127.0.0.1:8765/).
Inspect flagged decisions, replay scenarios, browse policy versions and compare measured benchmarks.
The **Run sample audit** action generates a separate, complete evidence bundle under `reports/workspace-audits`.
Use `--reports PATH` to choose a separate reports directory.
The simulator still exposes `GET /health` and `POST /v1/events`.

## Yubi alignment and scale

YuVoice provides voice automation. YuCI provides transcription, conversation intelligence and QA. PRAMAAN demonstrates independent decision proofs, exact financial checks, borrower history and a simulated pre-action gate. The [public research](docs/YUBI_ECOSYSTEM_RESEARCH.md) and [proposed adapters](docs/YUBI_INTEGRATION_ARCHITECTURE.md) describe how these interfaces could align.

For production scale, partition by authorized borrower scope and preserve per-key ordering, with bounded queues and durable checkpoints. Cross-tenant work can run independently. Real tool execution requires downstream idempotency and reconciliation. The local gateway's SQLite writer, in-memory event ordering, CPU-bound semantic parsing and audit-disk traffic are distinct scaling boundaries. [Threat model](docs/THREAT_MODEL.md) · [Security architecture](docs/SECURITY_ARCHITECTURE.md)

Audio inference, proprietary model measurements and live production interposition require authorized integrations. The static dashboard presents measured artifacts from synthetic data. The supported rules cover selected controls and do not constitute a legal-compliance certification.

## Repository map

| Path | Contents |
| --- | --- |
| `src/pramaan` | Event ingestion, policy, state, kernel, gateway, formal and evaluation code |
| `configs` | Tenant and source registry, lexicon, and effective-dated policy packs |
| `data/scenarios` and `data/evaluation` | Reproducible scenarios and labelled evaluation texts |
| `tests` | Unit, invariant, property, concurrency, scenario, API and smoke tests |
| `docs` | Research, decisions, evidence, risk model and defense notes |
| `reports` | Local generated evidence |
| [SUBMISSION.md](SUBMISSION.md) | Eight-section challenge write-up |
