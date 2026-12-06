# Security architecture

## Local trust boundary

The simulator binds to loopback. The adapter accepts JSON events with a 64 KiB body cap. It applies the typed schema before calling the gateway and rejects caller-supplied gateway events. The dispatcher evaluates the full event in one process. Report content is escaped and the dashboard accepts only its hash-pinned filter script.

The event envelope carries claimed source identity for test reproducibility. An authorized production bridge would bind registered producer identity and tenant at transport ingress and enforce producer-specific event permissions. Keep sensitive speech and raw documents outside shared reports. Real evidence needs access control, retention, data classification and credential scanning before persistence.

## Durability and recovery

SQLite immediate transactions serialize durable decisions. A failed transaction rolls back. Committed keys, consent epochs, reservations and terminated sessions survive restart. Rebuild conversation and semantic state from the ordered authoritative stream before reopening a session.

Store audit anchors separately from the log. When HMAC is enabled, the same key is required for verification. Keep keys in a secret store and define rotation before connecting a shared sink. The certificate checker recomputes arbitration and integrity from the recorded obligations. Trust in the underlying business evidence comes from authenticated ingress.

| Priority | Production dependency | Required design |
| --- | --- | --- |
| High | External effects | Transactional outbox or downstream idempotent acceptance with reconciliation for ambiguous outcomes. |
| High | Authenticated sources | Enforce source and tenant authorization, including access to metrics and reports. |
| High | Durable borrower context | Persist ordered offsets and recover state before resuming a borrower shard. |
| Medium | Capacity and availability | Bounded queues, isolation at shard boundaries and tests for saturation and dependency failures. |
| Medium | Report storage | Controlled retention with encryption, separately held anchors and independently managed keys. |
