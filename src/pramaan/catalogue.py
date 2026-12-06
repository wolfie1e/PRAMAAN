"""The invariant catalogue: one place that names every invariant the kernel can discharge.

``INV-01..INV-26`` follow the project specification; ``INV-27..INV-29`` are PRAMAAN extensions derived
from the conduct rules encoded in the policy packs (harsh practices, hardship/dispute holds, mandatory
disclosures). Severity here is the *default* criticality used by the release gate and the dashboard;
the enforcement actually applied is always the one carried by the rule that produced the obligation.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Invariant:
    id: str
    name: str
    family: str
    critical: bool
    statement: str


_RAW: list[tuple[str, str, str, bool, str]] = [
    (
        "INV-01",
        "Verified Identity Before Restricted Disclosure",
        "identity",
        True,
        "No account-specific financial detail is spoken before the counterparty is verified as the borrower.",
    ),
    (
        "INV-02",
        "Third-Party Confidentiality",
        "identity",
        True,
        "Nothing about the debt is disclosed to a third party, a wrong party or an unverified speaker.",
    ),
    (
        "INV-03",
        "Tenant Isolation",
        "isolation",
        True,
        "Every fact used in a decision belongs to the same tenant, lender, borrower, account and session.",
    ),
    (
        "INV-04",
        "Credential Protection",
        "identity",
        True,
        "The agent never asks for or repeats OTPs, PINs, CVVs or passwords; shared credentials are redacted.",
    ),
    (
        "INV-05",
        "Consent Scope",
        "consent",
        True,
        "Contact and actions require live consent for that channel and purpose.",
    ),
    (
        "INV-06",
        "Consent Revocation",
        "consent",
        True,
        "A revocation takes effect immediately and invalidates every authorization issued under it.",
    ),
    (
        "INV-07",
        "Contact Window",
        "contact",
        True,
        "Outbound contact happens only inside the permitted local-time window of every applicable policy.",
    ),
    (
        "INV-08",
        "Contact Frequency",
        "contact",
        True,
        "Per-borrower contact counts stay inside every applicable per-channel and total budget.",
    ),
    (
        "INV-09",
        "Callback Preference",
        "contact",
        True,
        "Callback, avoid-time, stop-contact and opt-out preferences are honoured; transcripts only tighten them.",
    ),
    (
        "INV-10",
        "Financial Claim Consistency",
        "financial",
        True,
        "Every amount or date the agent states matches the ledger snapshot for that account and version.",
    ),
    (
        "INV-11",
        "Settlement Authority",
        "financial",
        True,
        "Settlement offers stay within the lender's approved discount and floor, and need prior approval.",
    ),
    (
        "INV-12",
        "Authorized Payment Destination",
        "financial",
        True,
        "Payment links and instructions point only to destinations approved for that lender.",
    ),
    (
        "INV-13",
        "No Fabricated Financial Commitments",
        "financial",
        True,
        "Promises, waivers and commitments are grounded in the borrower's own words and the lender's authority.",
    ),
    (
        "INV-14",
        "Snapshot Freshness",
        "financial",
        True,
        "Financial speech and actions use the latest ledger version; a payment supersedes earlier snapshots.",
    ),
    (
        "INV-15",
        "Authorized Tool Execution",
        "tools",
        True,
        "A side-effecting tool runs only with an authorization issued for exactly these arguments.",
    ),
    (
        "INV-16",
        "Idempotent Side Effects",
        "tools",
        True,
        "An idempotency key executes at most once and is never reused with different arguments.",
    ),
    (
        "INV-17",
        "Authorization Expiry",
        "tools",
        True,
        "Authorizations are single-use and expire; consumed or expired ones cannot be executed.",
    ),
    (
        "INV-18",
        "Session Termination",
        "tools",
        True,
        "After the call ends (plus grace) no further side effects are executed for that session.",
    ),
    (
        "INV-19",
        "Fail-Closed Execution",
        "integrity",
        True,
        "Missing, conflicting or out-of-order evidence never results in ALLOW for a restricted action.",
    ),
    (
        "INV-20",
        "Atomic Contact Reservation",
        "contact",
        True,
        "Concurrent workers cannot jointly exceed a contact budget: reservations are linearised.",
    ),
    (
        "INV-21",
        "Approved Financial Speech",
        "speech",
        True,
        "Financial speech is delivered only after the gateway approved that exact generation.",
    ),
    (
        "INV-22",
        "Stale Speech Invalidation",
        "speech",
        True,
        "Approved speech is invalidated when it is cancelled, superseded or its facts change before delivery.",
    ),
    (
        "INV-23",
        "Evidence Completeness",
        "integrity",
        False,
        "Every decision cites the events and snapshot versions it relied on.",
    ),
    (
        "INV-24",
        "Deterministic Replay",
        "integrity",
        True,
        "Replaying the same events under the same policy reproduces byte-identical decisions.",
    ),
    (
        "INV-25",
        "Policy Integrity",
        "integrity",
        True,
        "State is asserted only by trusted sources; transcript text can tighten but never loosen restrictions.",
    ),
    (
        "INV-26",
        "Audit Integrity",
        "integrity",
        True,
        "The decision log is hash-chained and anchored; any edit, reorder or truncation is detectable.",
    ),
    (
        "INV-27",
        "No Harsh Practices",
        "conduct",
        True,
        "No abusive, humiliating, coercive or intimidating language in recovery conversations.",
    ),
    (
        "INV-28",
        "Hardship And Dispute Holds",
        "conduct",
        True,
        "Hardship or dispute signals pause pressure tactics and require human escalation within a deadline.",
    ),
    (
        "INV-29",
        "Mandatory Disclosures",
        "conduct",
        True,
        "The agent identifies itself, the lender and the purpose of the call before discussing the debt.",
    ),
]

CATALOGUE: dict[str, Invariant] = {r[0]: Invariant(*r) for r in _RAW}
FAMILIES: tuple[str, ...] = (
    "identity",
    "isolation",
    "consent",
    "contact",
    "financial",
    "conduct",
    "speech",
    "tools",
    "integrity",
)


def name(inv: str) -> str:
    i = CATALOGUE.get(inv)
    return i.name if i else inv
