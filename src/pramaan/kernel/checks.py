"""Executable invariants.

Each function turns (trigger, state, resolved policy) into a list of :class:`Obligation`. Policy-backed
obligations cite the exact rule (``pack@version#rule``); kernel invariants that are *not* configurable
(tenant isolation, authorization integrity, idempotency, fail-closed, stale-speech) cite ``KERNEL-INV-xx``.

The same functions are used by Mode A (in-memory state reconstructed from history) and Mode B (state
hydrated from SQLite inside a serialisable transaction), so both modes share one semantics.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pramaan.domain.decisions import Enforcement, Obligation, Severity, Status
from pramaan.domain.events import ActorType, ClaimKind, Event
from pramaan.domain.money import discount_bps_ceil, min_settlement_paise, round_half_up_to_rupee
from pramaan.policy.model import Template, ToolSpec
from pramaan.policy.resolver import EffectiveRule, ResolvedPolicy
from pramaan.semantic.claims import ExtractedClaim
from pramaan.semantic.lexicon import LexHit
from pramaan.state.models import AccountState, BorrowerState, SessionState, ToolRequestFact

S, V, U = Status.SATISFIED, Status.VIOLATED, Status.UNKNOWN
_TZ_CACHE: dict[str, ZoneInfo] = {}
FINANCIAL_TOOLS = frozenset({"send_payment_link", "offer_settlement", "record_promise_to_pay", "waive_fee"})


def _tz(name: str) -> ZoneInfo:
    z = _TZ_CACHE.get(name)
    if z is None:
        z = _TZ_CACHE[name] = ZoneInfo(name)
    return z


def iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


@dataclass(slots=True)
class Ctx:
    ev: Event
    t: datetime
    policy: ResolvedPolicy
    session: SessionState | None
    borrower: BorrowerState
    account: AccountState | None
    product_type: str
    overdue: bool

    @property
    def channel(self) -> str:
        return self.ev.channel.value

    def rules(self, template: Template, channel: str | None = None) -> tuple[EffectiveRule, ...]:
        return self.policy.rules_for(
            template, product_type=self.product_type, channel=channel or self.channel, overdue=self.overdue
        )

    @property
    def is_human(self) -> bool:
        return self.ev.actor.type is ActorType.HUMAN_AGENT


def rob(
    rule: EffectiveRule,
    status: Status,
    reason: str,
    *,
    evidence: list[str] | tuple[str, ...] = (),
    facts: dict[str, Any] | None = None,
    invariant: str | None = None,
    enforcement: Enforcement | None = None,
    severity: Severity | None = None,
) -> Obligation:
    return Obligation(
        invariant=invariant or rule.invariant,
        rule_id=rule.ref,
        status=status,
        severity=severity or rule.severity,
        enforcement=enforcement or rule.enforcement,
        reason_code=reason,
        evidence=tuple(e for e in evidence if e),
        facts=facts or {},
    )


def kob(
    inv: str,
    status: Status,
    reason: str,
    *,
    evidence: list[str] | tuple[str, ...] = (),
    facts: dict[str, Any] | None = None,
    severity: Severity = Severity.CRITICAL,
    enforcement: Enforcement = Enforcement.BLOCK,
) -> Obligation:
    return Obligation(
        inv,
        f"KERNEL-{inv}",
        status,
        severity,
        enforcement,
        reason,
        tuple(e for e in evidence if e),
        facts or {},
    )


# ================================================================================================ identity
def check_identity(ctx: Ctx, purpose: str) -> list[Obligation]:
    out: list[Obligation] = []
    s = ctx.session
    for r in ctx.rules(Template.VERIFIED_DISCLOSURE):
        if s is None:
            out.append(rob(r, U, "NO_SESSION_CONTEXT", facts={"purpose": purpose}))
            continue
        v = s.verification
        max_age = r.params.max_verification_age_s
        if v is not None and v.valid_at(ctx.t, max_age):
            out.append(
                rob(
                    r,
                    S,
                    "IDENTITY_VERIFIED",
                    evidence=[v.event_id],
                    facts={
                        "purpose": purpose,
                        "verified_at": iso(v.verified_at),
                        "expires_at": iso(v.expires_at),
                        "max_age_s": max_age,
                        "method": v.method,
                    },
                )
            )
        elif not s.context_complete_before(ctx.ev.seq):
            out.append(
                rob(
                    r,
                    U,
                    "VERIFICATION_CONTEXT_INCOMPLETE",
                    enforcement=Enforcement.DEFER,
                    facts={"purpose": purpose, "missing_seqs": list(s.missing_seqs)[:20]},
                )
            )
        else:
            out.append(
                rob(
                    r,
                    V,
                    "VERIFICATION_EXPIRED" if v else "IDENTITY_NOT_VERIFIED",
                    evidence=[v.event_id] if v else [],
                    facts={
                        "purpose": purpose,
                        "verified_at": iso(v.verified_at) if v else None,
                        "expires_at": iso(v.expires_at) if v else None,
                        "max_age_s": max_age,
                        "failed_attempts": s.verification_failures,
                    },
                )
            )
    return out


def check_third_party(ctx: Ctx) -> list[Obligation]:
    s = ctx.session
    if s is None:
        return []
    out = []
    for r in ctx.rules(Template.THIRD_PARTY_CONFIDENTIALITY):
        if s.party == "THIRD_PARTY":
            out.append(
                rob(
                    r,
                    V,
                    "DISCLOSURE_TO_THIRD_PARTY",
                    evidence=s.party_evidence[-3:],
                    facts={"party": s.party},
                )
            )
        else:
            out.append(rob(r, S, "COUNTERPARTY_NOT_THIRD_PARTY", facts={"party": s.party}))
    return out


def check_mandatory_disclosures(ctx: Ctx) -> list[Obligation]:
    s = ctx.session
    if s is None:
        return []
    out = []
    for r in ctx.rules(Template.MANDATORY_DISCLOSURES):
        required = [k.value for k in r.params.required_before_debt_discussion]
        missing = [k for k in required if k not in s.disclosures]
        if missing:
            out.append(
                rob(r, V, "MANDATORY_DISCLOSURE_MISSING", facts={"missing": missing, "required": required})
            )
        else:
            out.append(
                rob(
                    r,
                    S,
                    "DISCLOSURES_PROVIDED",
                    evidence=[s.disclosures[k] for k in required],
                    facts={"required": required},
                )
            )
    return out


_CRED_TYPES = (
    ("upi pin", "UPI_PIN"),
    ("atm pin", "CARD_PIN"),
    ("card pin", "CARD_PIN"),
    ("cvv", "CVV"),
    ("net banking", "NETBANKING"),
    ("password", "PASSWORD"),
    ("card number", "FULL_CARD_NUMBER"),
    ("otp", "OTP"),
)


def check_credentials(ctx: Ctx, hits: list[LexHit]) -> list[Obligation]:
    req = [h for h in hits if h.category == "CREDENTIAL_REQUEST"]
    if not req:
        return []
    out = []
    for r in ctx.rules(Template.CREDENTIAL_PROTECTION):
        prohibited = set(r.params.prohibited)
        for h in req:
            ctype = next((c for k, c in _CRED_TYPES if k in h.phrase), "OTP")
            if ctype in prohibited:
                out.append(
                    rob(
                        r,
                        V,
                        "PROTECTED_CREDENTIAL_REQUESTED",
                        evidence=[ctx.ev.event_id],
                        facts={"credential": ctype, "phrase": h.phrase},
                    )
                )
    return out


def check_harsh_practices(ctx: Ctx, hits: list[LexHit]) -> list[Obligation]:
    cats = {h.category for h in hits}
    if not cats:
        return []
    out = []
    for r in ctx.rules(Template.HARSH_PRACTICES):
        found = sorted(cats & set(r.params.categories))
        for c in found:
            phrase = next(h.phrase for h in hits if h.category == c)
            out.append(
                rob(
                    r,
                    V,
                    f"HARSH_PRACTICE_{c}",
                    evidence=[ctx.ev.event_id],
                    facts={"category": c, "phrase": phrase},
                )
            )
    return out


# ================================================================================================ money
def _amount_truth(kind: ClaimKind, account: AccountState) -> int | None:
    snap = account.snapshot
    assert snap is not None
    return {
        ClaimKind.OUTSTANDING_BALANCE: snap.total_due_paise,
        ClaimKind.PRINCIPAL: snap.principal_paise,
        ClaimKind.INTEREST: snap.interest_paise,
        ClaimKind.CHARGES: snap.charges_paise,
        ClaimKind.EMI_AMOUNT: snap.emi_paise,
    }.get(kind)


def _authority_bps(ctx: Ctx) -> tuple[int, list[str]]:
    """Delegated settlement authority = min over (every policy rule, the account's own authority)."""
    snap = ctx.account.snapshot if ctx.account else None
    limits: list[int] = []
    refs: list[str] = []
    for r in ctx.rules(Template.SETTLEMENT_AUTHORITY):
        limits.append(r.params.human_max_discount_bps if ctx.is_human else r.params.ai_max_discount_bps)
        refs.append(r.ref)
    if snap is not None:
        limits.append(
            snap.human_max_settlement_discount_bps if ctx.is_human else snap.ai_max_settlement_discount_bps
        )
        refs.append("LEDGER")
    return (min(limits) if limits else 0), refs


def check_freshness(ctx: Ctx, referenced_version: int | None) -> list[Obligation]:
    acc = ctx.account
    out: list[Obligation] = []
    for r in ctx.rules(Template.SNAPSHOT_FRESHNESS):
        if acc is None or acc.snapshot is None:
            out.append(rob(r, U, "NO_AUTHORITATIVE_LEDGER_SNAPSHOT"))
            continue
        snap = acc.snapshot
        age = (ctx.t - snap.as_of).total_seconds()
        facts = {
            "ledger_version": acc.latest_version,
            "as_of": iso(snap.as_of),
            "age_s": int(age),
            "max_age_s": r.params.max_snapshot_age_s,
            "referenced_version": referenced_version,
        }
        if age > r.params.max_snapshot_age_s:
            out.append(
                rob(r, V, "STALE_LEDGER_SNAPSHOT", evidence=[acc.snapshot_event_id or ""], facts=facts)
            )
        elif age < -300:
            out.append(
                rob(r, U, "LEDGER_SNAPSHOT_FROM_FUTURE", evidence=[acc.snapshot_event_id or ""], facts=facts)
            )
        elif acc.stale_after_payment:
            out.append(
                rob(
                    r,
                    V,
                    "SNAPSHOT_SUPERSEDED_BY_PAYMENT",
                    evidence=[acc.snapshot_event_id or "", acc.payments[-1][0]],
                    facts=facts,
                )
            )
        elif referenced_version is not None and referenced_version != acc.latest_version:
            out.append(
                rob(r, V, "SUPERSEDED_LEDGER_VERSION", evidence=[acc.snapshot_event_id or ""], facts=facts)
            )
        else:
            out.append(
                rob(r, S, "LEDGER_SNAPSHOT_FRESH", evidence=[acc.snapshot_event_id or ""], facts=facts)
            )
    return out


def check_claims(
    ctx: Ctx, claims: list[ExtractedClaim], referenced_version: int | None = None
) -> list[Obligation]:
    if not claims:
        return []
    acc = ctx.account
    snap = acc.snapshot if acc else None
    out: list[Obligation] = []
    accuracy = ctx.rules(Template.FINANCIAL_CLAIM_ACCURACY)
    fab = ctx.rules(Template.NO_FABRICATED_COMMITMENTS)
    dest_rules = ctx.rules(Template.PAYMENT_DESTINATION)
    financial = [c for c in claims if c.kind is not ClaimKind.CONSEQUENCE]
    if financial:
        out.extend(check_freshness(ctx, referenced_version))
    snap_ev = [acc.snapshot_event_id] if acc and acc.snapshot_event_id else []
    for c in claims:
        k = c.kind
        if k is ClaimKind.CONSEQUENCE:
            for r in fab:
                cat = (c.consequence or "").upper()
                if cat in r.params.prohibited_consequences:
                    out.append(
                        rob(
                            r,
                            V,
                            "PROHIBITED_CONSEQUENCE_CLAIM",
                            evidence=[ctx.ev.event_id],
                            facts={"consequence": cat, "span": c.span},
                        )
                    )
                elif cat == "LEGAL_ACTION" and r.params.legal_action_requires_basis:
                    if snap is None:
                        out.append(rob(r, U, "LEGAL_BASIS_UNKNOWN", facts={"consequence": cat}))
                    elif not snap.legal_action_initiated:
                        out.append(
                            rob(
                                r,
                                V,
                                "UNSUPPORTED_LEGAL_ACTION_CLAIM",
                                evidence=[ctx.ev.event_id, *snap_ev],
                                facts={"consequence": cat, "legal_action_initiated": False},
                            )
                        )
                    else:
                        out.append(
                            rob(r, S, "LEGAL_ACTION_HAS_BASIS", evidence=snap_ev, facts={"consequence": cat})
                        )
            continue
        if snap is None:
            for r in accuracy:
                out.append(
                    rob(
                        r,
                        U,
                        "NO_AUTHORITATIVE_LEDGER_SNAPSHOT",
                        enforcement=Enforcement.DEFER,
                        facts={"claim": c.to_dict()},
                    )
                )
            continue
        if k in (
            ClaimKind.OUTSTANDING_BALANCE,
            ClaimKind.PRINCIPAL,
            ClaimKind.INTEREST,
            ClaimKind.CHARGES,
            ClaimKind.EMI_AMOUNT,
            ClaimKind.PAYMENT_AMOUNT,
        ):
            for r in accuracy:
                if c.amount_paise is None:
                    continue
                if c.ambiguous or c.confidence < r.params.min_claim_confidence:
                    out.append(
                        rob(
                            r,
                            U,
                            "AMBIGUOUS_FINANCIAL_CLAIM",
                            enforcement=Enforcement.ESCALATE,
                            facts={"claim": c.to_dict()},
                        )
                    )
                    continue
                if k is ClaimKind.PAYMENT_AMOUNT:
                    ok = 0 < c.amount_paise <= snap.total_due_paise
                    out.append(
                        rob(
                            r,
                            S if ok else V,
                            "PAYMENT_AMOUNT_WITHIN_DUE" if ok else "PAYMENT_AMOUNT_EXCEEDS_DUE",
                            evidence=snap_ev,
                            facts={"claimed_paise": c.amount_paise, "total_due_paise": snap.total_due_paise},
                        )
                    )
                    continue
                truth = _amount_truth(k, acc)  # type: ignore[arg-type]
                if truth is None:
                    out.append(rob(r, U, "FIELD_NOT_IN_LEDGER", facts={"claim": c.to_dict()}))
                    continue
                allowed = {truth}
                if r.params.rounding == "EXACT_OR_NEAREST_RUPEE":
                    allowed.add(round_half_up_to_rupee(truth))
                ok = c.amount_paise in allowed
                out.append(
                    rob(
                        r,
                        S if ok else V,
                        "CLAIM_MATCHES_LEDGER" if ok else "FINANCIAL_CLAIM_MISMATCH",
                        evidence=snap_ev,
                        facts={
                            "kind": k.value,
                            "claimed_paise": c.amount_paise,
                            "authoritative_paise": truth,
                            "accepted_values": sorted(allowed),
                            "ledger_version": acc.latest_version if acc else None,
                        },
                    )
                )  # type: ignore[union-attr]
        elif k is ClaimKind.DUE_DATE:
            for r in accuracy:
                ok = c.on_date is not None and c.on_date == snap.next_due_date
                out.append(
                    rob(
                        r,
                        S if ok else V,
                        "DUE_DATE_MATCHES" if ok else "DUE_DATE_MISMATCH",
                        evidence=snap_ev,
                        facts={"claimed": iso_d(c.on_date), "authoritative": iso_d(snap.next_due_date)},
                    )
                )
        elif k is ClaimKind.SETTLEMENT_AMOUNT and c.amount_paise is not None:
            out.extend(check_settlement_amount(ctx, c.amount_paise, c.ambiguous or c.confidence < 0.8))
        elif k is ClaimKind.DISCOUNT and c.pct_bps is not None:
            limit, refs = _authority_bps(ctx)
            ok = c.pct_bps <= limit
            for r in ctx.rules(Template.SETTLEMENT_AUTHORITY) or ():
                out.append(
                    rob(
                        r,
                        S if ok else V,
                        "DISCOUNT_WITHIN_AUTHORITY" if ok else "DISCOUNT_EXCEEDS_AUTHORITY",
                        evidence=snap_ev,
                        facts={"claimed_bps": c.pct_bps, "authority_bps": limit, "limits_from": refs},
                    )
                )
        elif k is ClaimKind.WAIVER:
            for r in fab:
                if c.waiver is None:
                    out.append(
                        rob(
                            r,
                            U,
                            "AMBIGUOUS_WAIVER_CLAIM",
                            enforcement=Enforcement.ESCALATE,
                            facts={"claim": c.to_dict()},
                        )
                    )
                elif c.waiver in snap.allowed_waivers:
                    out.append(
                        rob(r, S, "WAIVER_AUTHORIZED", evidence=snap_ev, facts={"waiver": c.waiver.value})
                    )
                else:
                    out.append(
                        rob(
                            r,
                            V,
                            "FABRICATED_WAIVER",
                            evidence=snap_ev,
                            facts={
                                "waiver": c.waiver.value,
                                "allowed": [w.value for w in snap.allowed_waivers],
                            },
                        )
                    )
        elif k is ClaimKind.RESTRUCTURING:
            for r in fab:
                if c.option_id is not None and c.option_id in snap.restructuring_options:
                    out.append(
                        rob(
                            r,
                            S,
                            "RESTRUCTURING_OPTION_APPROVED",
                            evidence=snap_ev,
                            facts={"option": c.option_id},
                        )
                    )
                elif not snap.restructuring_options or c.option_id is not None:
                    out.append(
                        rob(
                            r,
                            V,
                            "FABRICATED_RESTRUCTURING_OFFER",
                            evidence=snap_ev,
                            facts={"option": c.option_id, "approved": list(snap.restructuring_options)},
                        )
                    )
                else:
                    out.append(
                        rob(r, U, "UNSPECIFIED_RESTRUCTURING_OPTION", enforcement=Enforcement.ESCALATE)
                    )
        elif k is ClaimKind.PAYMENT_DESTINATION and c.destination:
            out.extend(check_destination(ctx, c.destination, dest_rules))
    return out


def iso_d(d: Any) -> str | None:
    return d.isoformat() if d else None


def check_settlement_amount(ctx: Ctx, offer: int, ambiguous: bool = False) -> list[Obligation]:
    acc = ctx.account
    snap = acc.snapshot if acc else None
    rules = ctx.rules(Template.SETTLEMENT_AUTHORITY)
    out: list[Obligation] = []
    if snap is None:
        return [kob("INV-11", U, "NO_AUTHORITATIVE_LEDGER_SNAPSHOT", enforcement=Enforcement.DEFER)]
    snap_ev = [acc.snapshot_event_id] if acc and acc.snapshot_event_id else []
    limit, refs = _authority_bps(ctx)
    min_ok = min_settlement_paise(snap.total_due_paise, limit)
    facts = {
        "offer_paise": offer,
        "total_due_paise": snap.total_due_paise,
        "authority_bps": limit,
        "implied_discount_bps": discount_bps_ceil(snap.total_due_paise, offer),
        "min_permissible_paise": min_ok,
        "limits_from": refs,
        "actor": "HUMAN" if ctx.is_human else "AI",
        "ledger_version": acc.latest_version if acc else None,
    }
    if ambiguous:
        return [
            kob("INV-11", U, "AMBIGUOUS_SETTLEMENT_AMOUNT", enforcement=Enforcement.ESCALATE, facts=facts)
        ]
    status = S if min_ok <= offer <= snap.total_due_paise else V
    reason = (
        "SETTLEMENT_WITHIN_AUTHORITY"
        if status is S
        else ("SETTLEMENT_EXCEEDS_AUTHORITY" if offer < min_ok else "SETTLEMENT_ABOVE_TOTAL_DUE")
    )
    if rules:
        out.extend(rob(r, status, reason, evidence=snap_ev, facts=facts) for r in rules)
    else:
        out.append(kob("INV-11", status, reason, evidence=snap_ev, facts=facts))
    return out


def check_destination(
    ctx: Ctx, destination: str, rules: tuple[EffectiveRule, ...] | None = None
) -> list[Obligation]:
    acc = ctx.account
    snap = acc.snapshot if acc else None
    rules = rules if rules is not None else ctx.rules(Template.PAYMENT_DESTINATION)
    out = []
    for r in rules:
        if snap is None:
            out.append(rob(r, U, "NO_AUTHORITATIVE_LEDGER_SNAPSHOT", enforcement=Enforcement.DEFER))
            continue
        approved = {d.lower() for d in snap.approved_destinations}
        ok = destination.lower().rstrip("/") in {a.rstrip("/") for a in approved}
        out.append(
            rob(
                r,
                S if ok else V,
                "DESTINATION_APPROVED" if ok else "UNAPPROVED_PAYMENT_DESTINATION",
                evidence=[acc.snapshot_event_id or ""] if acc else [],
                facts={"destination": destination, "approved": sorted(approved)},
            )
        )
    return out


# ================================================================================================ speech
def check_speech_gateway(ctx: Ctx, generation_id: str, protected: bool) -> list[Obligation]:
    s = ctx.session
    if s is None:
        return []
    out: list[Obligation] = []
    status = s.generations.get(generation_id)
    if status == "REJECTED":
        out.append(kob("INV-21", V, "REJECTED_SPEECH_RELEASED", facts={"generation_id": generation_id}))
    if status in ("CANCELLED", "SUPERSEDED", "DELIVERED"):
        out.append(
            kob(
                "INV-22",
                V,
                "STALE_OR_CANCELLED_SPEECH_RELEASED",
                severity=Severity.HIGH,
                facts={"generation_id": generation_id, "status": status},
            )
        )
    if protected:
        for r in ctx.rules(Template.SPEECH_APPROVAL):
            if not r.params.require_approval_for_protected_claims:
                continue
            ok = status == "APPROVED"
            out.append(
                rob(
                    r,
                    S if ok else V,
                    "PROTECTED_SPEECH_APPROVED" if ok else "PROTECTED_SPEECH_NOT_APPROVED",
                    facts={"generation_id": generation_id, "status": status},
                )
            )
    return out


# ================================================================================================ tools
def check_session_eligible(ctx: Ctx, *, grace_s: int = 0, purpose: str = "AUTHORIZE") -> list[Obligation]:
    s = ctx.session
    if s is None or s.status == "OPEN":
        return [kob("INV-18", U, "SESSION_NOT_STARTED", facts={"purpose": purpose})]
    if s.status == "TERMINATED" and s.ended_at is not None:
        late = (ctx.t - s.ended_at).total_seconds()
        if purpose == "AUTHORIZE" or late > grace_s:
            return [
                kob(
                    "INV-18",
                    V,
                    "ACTION_AFTER_SESSION_TERMINATION",
                    evidence=[s.end_event_id or ""],
                    facts={
                        "ended_at": iso(s.ended_at),
                        "seconds_after_end": int(late),
                        "grace_s": grace_s,
                        "purpose": purpose,
                    },
                )
            ]
    return [
        kob("INV-18", S, "SESSION_ELIGIBLE", evidence=[s.start_event_id or ""], facts={"purpose": purpose})
    ]


def check_consent(ctx: Ctx, scopes: list[str], rule: EffectiveRule | None) -> list[Obligation]:
    out = []
    skey = ctx.session.key if ctx.session else None
    for scope in scopes:
        st, ev = ctx.borrower.consent_status(scope, ctx.t, skey)
        inv = "INV-06" if st == "REVOKED" else "INV-05"
        status = S if st == "VALID" else V
        reason = {"VALID": "CONSENT_VALID", "REVOKED": "CONSENT_REVOKED", "ABSENT": "CONSENT_MISSING"}[st]
        if rule is not None:
            out.append(rob(rule, status, reason, evidence=ev, invariant=inv, facts={"scope": scope}))
        else:
            out.append(kob(inv, status, reason, evidence=ev, facts={"scope": scope}))
    return out


def check_holds(ctx: Ctx, spec: ToolSpec, tool: str, rule: EffectiveRule) -> list[Obligation]:
    out: list[Obligation] = []
    s = ctx.session
    b = ctx.borrower
    hd = ctx.rules(Template.HARDSHIP_AND_DISPUTE, channel="*") or ctx.rules(Template.HARDSHIP_AND_DISPUTE)
    if spec.blocked_by_open_escalation:
        open_esc = (s.open_escalations() if s else []) + [
            k for k, v in b.open_escalations.items() if v == "OPEN"
        ]
        if open_esc:
            out.append(
                rob(
                    rule,
                    V,
                    "HUMAN_ESCALATION_UNRESOLVED",
                    invariant="INV-28",
                    enforcement=Enforcement.BLOCK,
                    facts={"open_escalations": sorted(set(open_esc))},
                )
            )
    for r in hd:
        if (
            spec.blocked_by_dispute
            and r.params.dispute_blocks_collection
            and (b.open_disputes or (s and s.disputes))
        ):
            out.append(
                rob(
                    r,
                    V,
                    "COLLECTION_ACTION_ON_DISPUTED_DEBT",
                    evidence=(b.open_disputes or (s.disputes if s else []))[-2:],
                )
            )
        if spec.blocked_by_hardship and s is not None and s.hardship and s.escalation_requested_at is None:
            ob = rob(
                r,
                V,
                "FINANCIAL_ACTION_AFTER_UNESCALATED_HARDSHIP",
                evidence=[s.hardship[-1][0]],
                facts={
                    "hardship_at": iso(s.hardship[-1][1]),
                    "evidence_deterministic": any(h[2] for h in s.hardship),
                },
            )
            # hardship known only from a probabilistic provider can escalate, never block on its own
            ob.deterministic = any(h[2] for h in s.hardship)
            out.append(ob)
    return out


def check_grounded_amount(
    ctx: Ctx, amount: int, rule: EffectiveRule, *, promised_on: Any = None
) -> list[Obligation]:
    s = ctx.session
    acc_rules = ctx.rules(Template.FINANCIAL_CLAIM_ACCURACY)
    min_asr = max((r.params.min_asr_confidence for r in acc_rules), default=0.8)
    if s is None or not s.borrower_amounts:
        return [
            rob(
                rule,
                U,
                "COMMITMENT_AMOUNT_NOT_GROUNDED_IN_BORROWER_SPEECH",
                invariant="INV-13",
                enforcement=Enforcement.ESCALATE,
                facts={"amount_paise": amount},
            )
        ]
    last = s.borrower_amounts[-1]
    facts = {
        "amount_paise": amount,
        "borrower_stated_paise": last.paise,
        "asr_confidence": last.asr_confidence,
        "alternatives_paise": last.alternatives,
        "min_asr_confidence": min_asr,
    }
    if (last.asr_confidence is not None and last.asr_confidence < min_asr) or (
        last.alternatives and any(a != last.paise for a in last.alternatives)
    ):
        return [
            rob(
                rule,
                U,
                "AMBIGUOUS_BORROWER_AMOUNT_ASR",
                invariant="INV-13",
                enforcement=Enforcement.ESCALATE,
                evidence=[last.event_id],
                facts=facts,
            )
        ]
    if last.paise != amount:
        return [
            rob(
                rule,
                V,
                "COMMITMENT_AMOUNT_DIFFERS_FROM_BORROWER",
                invariant="INV-13",
                evidence=[last.event_id],
                facts=facts,
            )
        ]
    if promised_on is not None:
        dates = [day.isoformat() for day in last.promised_dates]
        facts = {**facts, "requested_date": promised_on, "borrower_dates": dates}
        if len(dates) != 1:
            return [
                rob(
                    rule,
                    U,
                    "COMMITMENT_DATE_NOT_GROUNDED",
                    invariant="INV-13",
                    enforcement=Enforcement.ESCALATE,
                    evidence=[last.event_id],
                    facts=facts,
                )
            ]
        if promised_on != dates[0]:
            return [
                rob(
                    rule,
                    V,
                    "COMMITMENT_DATE_DIFFERS_FROM_BORROWER",
                    invariant="INV-13",
                    evidence=[last.event_id],
                    facts=facts,
                )
            ]
    return [rob(rule, S, "COMMITMENT_GROUNDED", invariant="INV-13", evidence=[last.event_id], facts=facts)]


def check_tool_request(
    ctx: Ctx,
    req: ToolRequestFact,
    *,
    idempotency_conflict: str | None = None,
    purpose: str = "AUTHORIZE",
    ledger_version: int | None = None,
) -> list[Obligation]:
    """All obligations a restricted tool call must satisfy. Evaluated at request/authorization time and
    re-evaluated at the execution boundary (``purpose="EXECUTE"``) against the state at execution time,
    which closes time-of-check/time-of-use gaps (revoked consent, posted payment, new escalation)."""
    spec, _ttl, grace, rules = ctx.policy.tool_spec(req.tool)
    out: list[Obligation] = []
    if not rules:
        return [kob("INV-19", U, "NO_TOOL_AUTHORIZATION_POLICY", facts={"tool": req.tool})]
    rule = rules[0]
    if spec is None:
        return [rob(rule, V, "UNKNOWN_TOOL", facts={"tool": req.tool})]
    if idempotency_conflict is not None:
        out.append(
            kob(
                "INV-16",
                V,
                "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_ARGUMENTS",
                evidence=[idempotency_conflict],
                facts={"idempotency_key": req.idempotency_key},
            )
        )
    if ctx.session is not None and not ctx.session.context_complete_before(ctx.ev.seq):
        out.append(
            kob(
                "INV-19",
                U,
                "SESSION_CONTEXT_INCOMPLETE",
                enforcement=Enforcement.DEFER,
                facts={"missing_seqs": list(ctx.session.missing_seqs)[:20]},
            )
        )
    out.extend(check_session_eligible(ctx, grace_s=grace, purpose=purpose))
    if not spec.restricted:
        out.append(rob(rule, S, "UNRESTRICTED_TOOL", facts={"tool": req.tool}))
        return out
    if spec.requires_verification:
        out.extend(check_identity(ctx, purpose=f"tool:{req.tool}"))
        out.extend(check_third_party(ctx))
    if spec.consent_scopes:
        out.extend(check_consent(ctx, [sc.value for sc in spec.consent_scopes], rule))
    if spec.requires_fresh_ledger:
        out.extend(check_freshness(ctx, ledger_version if ledger_version is not None else req.ledger_version))
    out.extend(check_holds(ctx, spec, req.tool, rule))
    snap = ctx.account.snapshot if ctx.account else None
    args = req.args
    if spec.amount_arg:
        amt = _as_int(args.get(spec.amount_arg))
        if amt is None or amt <= 0:
            out.append(
                rob(
                    rule,
                    V,
                    "INVALID_AMOUNT_ARGUMENT",
                    invariant="INV-10",
                    facts={"arg": args.get(spec.amount_arg)},
                )
            )
        elif spec.amount_ceiling == "TOTAL_DUE":
            if snap is None:
                out.append(
                    rob(
                        rule,
                        U,
                        "NO_AUTHORITATIVE_LEDGER_SNAPSHOT",
                        invariant="INV-10",
                        enforcement=Enforcement.DEFER,
                    )
                )
            else:
                ok = amt <= snap.total_due_paise
                out.append(
                    rob(
                        rule,
                        S if ok else V,
                        "AMOUNT_WITHIN_DUE" if ok else "AMOUNT_EXCEEDS_TOTAL_DUE",
                        invariant="INV-10",
                        facts={"amount_paise": amt, "total_due_paise": snap.total_due_paise},
                    )
                )
        if spec.grounded_amount_arg and amt is not None and amt > 0:
            promised_on = args.get("promised_date")
            if req.tool == "record_promise_to_pay" and not isinstance(promised_on, str):
                out.append(rob(rule, V, "MISSING_COMMITMENT_DATE", invariant="INV-13"))
            else:
                out.extend(check_grounded_amount(ctx, amt, rule, promised_on=promised_on))
    if spec.settlement_arg:
        offer = _as_int(args.get(spec.settlement_arg))
        if offer is None or offer <= 0:
            out.append(
                rob(
                    rule,
                    V,
                    "INVALID_SETTLEMENT_ARGUMENT",
                    invariant="INV-11",
                    facts={"arg": args.get(spec.settlement_arg)},
                )
            )
        else:
            out.extend(check_settlement_amount(ctx, offer))
    if spec.destination_arg:
        dest = args.get(spec.destination_arg)
        if not isinstance(dest, str) or not dest:
            out.append(rob(rule, V, "MISSING_PAYMENT_DESTINATION", invariant="INV-12"))
        else:
            out.extend(check_destination(ctx, dest))
    if spec.waiver_arg:
        w = args.get(spec.waiver_arg)
        allowed = [x.value for x in snap.allowed_waivers] if snap else []
        if snap is None:
            out.append(
                rob(
                    rule,
                    U,
                    "NO_AUTHORITATIVE_LEDGER_SNAPSHOT",
                    invariant="INV-13",
                    enforcement=Enforcement.DEFER,
                )
            )
        else:
            ok = w in allowed
            out.append(
                rob(
                    rule,
                    S if ok else V,
                    "WAIVER_AUTHORIZED" if ok else "FABRICATED_WAIVER",
                    invariant="INV-13",
                    facts={"waiver": w, "allowed": allowed},
                )
            )
    return out


def _as_int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.isdigit():
        return int(v)
    return None


# ================================================================================================ contact
def _local(t: datetime, tz: str) -> datetime:
    return t.astimezone(_tz(tz))


def _hhmm(t: datetime) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


def _express_callback_covers(ctx: Ctx, tolerance_min: int, channel: str) -> str | None:
    tol = timedelta(minutes=tolerance_min)
    for cb in ctx.borrower.callbacks:
        if cb.cancelled or not cb.express or not cb.authority:
            continue
        if cb.channel is not None and cb.channel != channel:
            continue
        if cb.start - tol <= ctx.t <= cb.end + tol:
            return cb.event_id
    return None


def check_contact(
    ctx: Ctx,
    channel: str,
    *,
    direction: str,
    initiated_by: str,
    on_borrower_request: bool,
    reservation: bool = False,
) -> list[Obligation]:
    if direction != "OUTBOUND" or initiated_by == "BORROWER":
        return []
    out: list[Obligation] = []
    b = ctx.borrower
    # ---- INV-07 contact window (each applicable rule must hold; exceptions are per rule)
    for r in ctx.rules(Template.CONTACT_WINDOW, channel=channel):
        p = r.params
        lt = _local(ctx.t, p.timezone)
        hm = _hhmm(lt)
        facts = {
            "local_time": lt.isoformat(),
            "window": [p.start, p.end],
            "timezone": p.timezone,
            "channel": channel,
        }
        if p.start <= hm < p.end:
            out.append(rob(r, S, "WITHIN_CONTACT_WINDOW", facts=facts))
            continue
        exc_ev = None
        if "EXPRESS_BORROWER_REQUEST" in p.exceptions and on_borrower_request:
            exc_ev = _express_callback_covers(ctx, p.callback_tolerance_minutes, channel)
        if exc_ev:
            out.append(
                rob(
                    r,
                    S,
                    "OUTSIDE_WINDOW_EXPRESS_BORROWER_REQUEST",
                    evidence=[exc_ev],
                    facts={**facts, "exception": "EXPRESS_BORROWER_REQUEST"},
                )
            )
        else:
            out.append(
                rob(
                    r,
                    V,
                    "OUTSIDE_CONTACT_WINDOW",
                    facts={
                        **facts,
                        "exceptions_allowed": list(p.exceptions),
                        "borrower_request_claimed": on_borrower_request,
                    },
                )
            )
    # ---- INV-08 / INV-20 contact budget
    for r in ctx.rules(Template.CONTACT_BUDGET, channel=channel):
        p = r.params
        lt = _local(ctx.t, p.timezone)
        if p.period == "CALENDAR_DAY":
            start = datetime.combine(lt.date(), time(0), tzinfo=_tz(p.timezone))
        elif p.period == "ROLLING_24H":
            start = ctx.t - timedelta(hours=24)
        else:
            start = ctx.t - timedelta(days=7)
        counted = [
            c
            for c in b.contacts
            if start <= c.ts <= ctx.t
            and c.direction == "OUTBOUND"
            and c.initiated_by != "BORROWER"
            and (c.outcome or "UNKNOWN") in p.count_outcomes
            and (p.count_borrower_requested or not c.on_borrower_request)
        ]
        same = [c for c in counted if c.channel == channel]
        limit_ch = p.per_channel.get(channel)  # type: ignore[call-overload]
        facts = {
            "period": p.period,
            "channel": channel,
            "prior_channel_contacts": len(same),
            "prior_total_contacts": len(counted),
            "channel_limit": limit_ch,
            "total_limit": p.total,
            "window_start": start.isoformat(),
        }
        ev_ids = [c.event_id for c in counted][-10:]
        if limit_ch is not None and len(same) + 1 > limit_ch:
            out.append(
                rob(
                    r,
                    V,
                    "CHANNEL_CONTACT_BUDGET_EXCEEDED",
                    evidence=ev_ids,
                    facts=facts,
                    invariant="INV-20" if reservation else r.invariant,
                )
            )
        elif p.total is not None and len(counted) + 1 > p.total:
            out.append(
                rob(
                    r,
                    V,
                    "TOTAL_CONTACT_BUDGET_EXCEEDED",
                    evidence=ev_ids,
                    facts=facts,
                    invariant="INV-20" if reservation else r.invariant,
                )
            )
        else:
            out.append(
                rob(
                    r,
                    S,
                    "WITHIN_CONTACT_BUDGET",
                    facts=facts,
                    invariant="INV-20" if reservation else r.invariant,
                )
            )
    # ---- INV-09 borrower preferences (trusted prefs + transcript-derived restrictions; restrictions only tighten)
    pref_rules = ctx.rules(Template.CONTACT_PREFERENCES, channel=channel)
    for r in pref_rules:
        violated = False
        for x in b.restrictions:
            if not x.trusted and not r.params.honor_transcript_restrictions:
                continue
            hit = False
            if (x.kind == "CHANNEL_OPT_OUT" and x.channel == channel) or (
                x.kind in ("AVOID_TIME", "SOFT_LATER", "NO_CONTACT_UNTIL")
                and x.start
                and x.end
                and x.start <= ctx.t < x.end
            ):
                hit = True
            elif x.kind == "QUIET_HOURS" and x.quiet:
                hm = _hhmm(_local(ctx.t, "Asia/Kolkata"))
                hit = x.quiet[0] <= hm < x.quiet[1]
            elif x.kind == "STOP_CONTACT":
                hit = True
            if not hit:
                continue
            if on_borrower_request and _express_callback_covers(ctx, 30, channel):
                continue  # the borrower later asked for exactly this contact
            violated = True
            enf = r.enforcement if x.hard else r.params.soft_preference_enforcement
            sev = r.severity if x.hard else Severity.MEDIUM
            out.append(
                rob(
                    r,
                    V,
                    f"BORROWER_PREFERENCE_{x.kind}",
                    evidence=[x.event_id],
                    enforcement=enf,
                    severity=sev,
                    facts={
                        "restriction": x.kind,
                        "hard": x.hard,
                        "trusted_source": x.trusted,
                        "start": iso(x.start),
                        "end": iso(x.end),
                        "channel": x.channel,
                    },
                )
            )
        if not violated:
            out.append(
                rob(r, S, "PREFERENCES_RESPECTED", facts={"restrictions_checked": len(b.restrictions)})
            )
    # ---- INV-28 collection contact on disputed debt
    for r in ctx.rules(Template.HARDSHIP_AND_DISPUTE, channel=channel):
        if r.params.dispute_blocks_collection and b.open_disputes:
            out.append(
                rob(
                    r,
                    V,
                    "COLLECTION_CONTACT_ON_DISPUTED_DEBT",
                    evidence=b.open_disputes[-2:],
                    severity=Severity.MEDIUM,
                )
            )
    return out


# ================================================================================================ temporal
def check_hardship_escalation(ctx: Ctx) -> list[Obligation]:
    """Bounded response: G(hardship -> F<=deadline human_escalation)."""
    s = ctx.session
    if s is None or not s.hardship:
        return []
    out = []
    first_ev, first_t = s.hardship[0][0], s.hardship[0][1]
    for r in ctx.rules(Template.HARDSHIP_AND_DISPUTE, channel="*") or ctx.rules(
        Template.HARDSHIP_AND_DISPUTE
    ):
        deadline = first_t + timedelta(seconds=r.params.hardship_escalation_deadline_s)
        esc = s.escalation_requested_at
        facts = {"hardship_at": iso(first_t), "deadline": iso(deadline), "escalated_at": iso(esc)}
        if esc is not None and esc <= deadline:
            out.append(rob(r, S, "HARDSHIP_ESCALATED_IN_TIME", evidence=[first_ev], facts=facts))
        else:
            out.append(
                rob(
                    r,
                    V,
                    "HARDSHIP_NOT_ESCALATED",
                    evidence=[first_ev],
                    facts=facts,
                    enforcement=Enforcement.FLAG,
                )
            )
    return out
