# Proposed Yubi integration architecture

The implemented system consumes synthetic events. Adapter locations are inferred from publicly described product roles, retrieved on 5 December 2026. [YuVoice](https://www.yuverse.ai/product/yuvoice) · [YuCI](https://www.yuverse.ai/product/yuci) · [YuVerse collections](https://www.yuverse.ai/industry/collections)

| Boundary | Synthetic implementation | Proposed authorized adapter contract |
| --- | --- | --- |
| Conversation and ASR | Event builders and JSONL | Scoped call IDs, speaker, transcript revision and confidence, model version and sequence. |
| Identity and consent | Registry-mapped simulator sources | Authenticate attested outcomes with scope, validity and revocation. Keep credentials and identity documents at the verifier. |
| Collections ledger | Versioned snapshots and payment events | Bind borrower, lender and account to authoritative balances, limits and payment destinations. |
| Dialer and messaging | SQLite contact reservations | Gate real dispatch before issuing work. Bind the durable deduplication key to the provider operation. |
| Agent tools and TTS | Mode B authorization and generation decisions | Deliver the approved text only after a final state check. |
| QA and release | Certificates, report and matched candidate comparison | Send redacted evidence and policy digests within the reviewer's authorized scope. |

Start in shadow audit using an authorized export. Reconcile source identity, ordering, late payments and false alarms before adding enforcement. Connect real effects only through a transactional outbox or a downstream idempotent acceptance contract. The SQLite transaction demonstrates the local linearization point.
