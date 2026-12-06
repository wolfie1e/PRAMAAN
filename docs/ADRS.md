# Architecture decisions

| Decision | Rationale | Trade-off and evidence |
| --- | --- | --- |
| ADR 01. Typed JSONL | Simple, inspectable export with strict input validation. | Parsing and ordering consume CPU. Sequencer properties test arrival independence. |
| ADR 02. Integer paise | Settlement floors and financial equality have exact boundaries. | Parse and format at edges. Tests cover decimal and Indian grouping inputs. |
| ADR 03. Effective-dated conjunction | Apply both lender and regulatory constraints. | Reject overlap and contradictory windows. SC-17 explains a policy-only replay change. |
| ADR 04. Deterministic authority | Trusted evidence controls high-impact actions. | Advisory findings add review signals. Held-out results quantify language coverage. |
| ADR 05. SQLite WAL | Immediate transactions serialize local reservations and authorizations. | One writer per database limits contention throughput. Thread, process and restart tests exercise the boundary. |
| ADR 06. Independent certificate checker | Verify decisions and arbitration without importing kernel logic. | Tamper evidence depends on an independent anchor. Source authority remains an ingress concern. |
| ADR 07. Shared audit and gate engine | Apply the same policy to observed and proposed actions. | Storage contention is a property of Mode B. SC-05 tests contested reservations. |
| ADR 08. Complete speech before approval | Later fragments can change an amount or negate a commitment. | Buffering raises release latency. The harness reports first token, clause and sentence boundaries. |
