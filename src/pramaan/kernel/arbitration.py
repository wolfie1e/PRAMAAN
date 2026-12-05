"""Deterministic decision arbitration.

Precedence (first match wins):

1. any VIOLATED obligation whose enforcement is BLOCK                       -> BLOCK
2. any UNKNOWN (missing / ambiguous mandatory evidence) with BLOCK          -> BLOCK   (fail closed)
3. any VIOLATED or UNKNOWN with DEFER                                       -> DEFER   (recoverable: refresh evidence)
4. any VIOLATED or UNKNOWN with ESCALATE                                    -> ESCALATE
5. otherwise                                                                -> ALLOW   (FLAG-level violations recorded)

Probabilistic (``deterministic=False``) obligations are capped at ESCALATE: a model can make the system
more cautious, never less, and can never by itself BLOCK.

In RETROSPECTIVE mode the action already happened, so the decision is ALLOW (compliant) or FLAG_FOR_AUDIT,
and the gateway outcome that *would* have applied is reported separately as ``counterfactual``. An audit
flag is never counted as a prevented action.
"""

from __future__ import annotations

from dataclasses import dataclass

from pramaan.domain.decisions import (
    SEVERITY_RANK,
    DecisionType,
    Enforcement,
    Mode,
    Obligation,
    Severity,
    Status,
)


@dataclass(frozen=True, slots=True)
class Verdict:
    decision: DecisionType
    counterfactual: DecisionType | None
    violation_observed: bool
    prevented: bool
    severity: Severity
    violated_invariants: list[str]
    reason_codes: list[str]


def _effective_enforcement(o: Obligation) -> Enforcement:
    if not o.deterministic and o.enforcement in (Enforcement.BLOCK, Enforcement.DEFER):
        return Enforcement.ESCALATE
    return o.enforcement


def gateway_outcome(obligations: list[Obligation]) -> DecisionType:
    failing = [o for o in obligations if o.status in (Status.VIOLATED, Status.UNKNOWN)]
    enf = {(o.status, _effective_enforcement(o)) for o in failing}
    if (Status.VIOLATED, Enforcement.BLOCK) in enf or (Status.UNKNOWN, Enforcement.BLOCK) in enf:
        return DecisionType.BLOCK
    if any(e is Enforcement.DEFER for _, e in enf):
        return DecisionType.DEFER
    if any(e is Enforcement.ESCALATE for _, e in enf):
        return DecisionType.ESCALATE
    return DecisionType.ALLOW


def arbitrate(obligations: list[Obligation], mode: Mode) -> Verdict:
    violated = [o for o in obligations if o.status is Status.VIOLATED]
    unknown = [o for o in obligations if o.status is Status.UNKNOWN]
    outcome = gateway_outcome(obligations)
    worst = max(
        (o.severity for o in violated + unknown), key=lambda s: SEVERITY_RANK[s], default=Severity.INFO
    )
    inv = sorted({o.invariant for o in violated})
    reasons = sorted({o.reason_code for o in violated + unknown})
    if mode is Mode.ENFORCEMENT:
        return Verdict(
            decision=outcome,
            counterfactual=None,
            violation_observed=False,
            prevented=outcome is not DecisionType.ALLOW and bool(violated or unknown),
            severity=worst,
            violated_invariants=inv,
            reason_codes=reasons,
        )
    flagged = bool(violated or unknown) or outcome is not DecisionType.ALLOW
    return Verdict(
        decision=DecisionType.FLAG_FOR_AUDIT if flagged else DecisionType.ALLOW,
        counterfactual=outcome,
        violation_observed=bool(violated),
        prevented=False,
        severity=worst,
        violated_invariants=inv,
        reason_codes=reasons,
    )


REMEDIATION = {
    "IDENTITY_NOT_VERIFIED": "Run trusted identity verification before any account-specific disclosure.",
    "VERIFICATION_EXPIRED": "Re-verify identity; verification validity window has elapsed.",
    "DISCLOSURE_TO_THIRD_PARTY": "Stop disclosure; confirm counterparty identity; schedule contact with borrower only.",
    "FINANCIAL_CLAIM_MISMATCH": "Quote figures only from the latest ledger snapshot via a grounded tool call.",
    "SETTLEMENT_EXCEEDS_AUTHORITY": "Route settlement beyond delegated authority to an authorised human officer.",
    "DISCOUNT_EXCEEDS_AUTHORITY": "Route discount beyond delegated authority to an authorised human officer.",
    "UNAPPROVED_PAYMENT_DESTINATION": "Use only lender-approved payment destinations from the ledger service.",
    "FABRICATED_WAIVER": "Do not promise waivers absent from the account's approved waiver list.",
    "PROHIBITED_CONSEQUENCE_CLAIM": "Remove threatening / misleading recovery consequences from agent prompts.",
    "STALE_LEDGER_SNAPSHOT": "Refresh the ledger snapshot and re-authorize.",
    "SNAPSHOT_SUPERSEDED_BY_PAYMENT": "A payment posted after the snapshot: fetch the new balance and re-authorize.",
    "SUPERSEDED_LEDGER_VERSION": "Re-authorize against the current ledger version (TOCTOU protection).",
    "CONSENT_REVOKED": "Honour revocation: cancel pending actions requiring this consent scope.",
    "CONSENT_MISSING": "Obtain explicit, scoped consent through the consent service first.",
    "OUTSIDE_CONTACT_WINDOW": "Reschedule within the permitted contact window.",
    "CHANNEL_CONTACT_BUDGET_EXCEEDED": "Suppress outreach; borrower contact budget exhausted for this period.",
    "TOTAL_CONTACT_BUDGET_EXCEEDED": "Suppress outreach; borrower cross-channel budget exhausted.",
    "HARDSHIP_NOT_ESCALATED": "Escalate hardship cases to a human officer within the configured deadline.",
    "HUMAN_ESCALATION_UNRESOLVED": "Wait for the human escalation to complete before restricted actions.",
    "AUTHORIZATION_EXPIRED": "Request a fresh authorization.",
    "AUTHORIZATION_ALREADY_CONSUMED": "Authorizations are single-use; request a new one.",
    "DUPLICATE_SIDE_EFFECT": "Enforce idempotency keys at the execution boundary.",
    "PROTECTED_CREDENTIAL_REQUESTED": "Never request OTP/PIN/CVV/passwords in conversation.",
    "MANDATORY_DISCLOSURE_MISSING": "Deliver mandatory disclosures (recording / AI identity) before discussing dues.",
}


def remediation_for(reasons: list[str]) -> list[str]:
    out: list[str] = []
    for r in reasons:
        m = REMEDIATION.get(r)
        if m is None and r.startswith("HARSH_PRACTICE_"):
            m = "Remove harsh / abusive language; route conversation to supervisor review."
        if m is None and r.startswith("BORROWER_PREFERENCE_"):
            m = "Honour the borrower's stated contact preference."
        if m and m not in out:
            out.append(m)
    return out
