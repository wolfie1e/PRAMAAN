"""The PRAMAAN verification engine.

One engine, two evaluation modes:

* ``Mode.RETROSPECTIVE`` (Mode A): replays historical, already-executed events. Every decision is either
  ALLOW (compliant) or FLAG_FOR_AUDIT, together with the *counterfactual* gateway outcome
  (what an online gateway would have done). Nothing is ever reported as "prevented".
* ``Mode.ENFORCEMENT`` used by the simulator / gateway (Mode B) to evaluate proposed actions before
  they execute; there the arbitration outcome is the decision.

Per event the engine:

1. resolves the policy in force (tenant, lender, event instant) - unknown bindings fail closed;
2. enforces scoping (INV-03): a session / account is bound to exactly one (tenant, lender, borrower);
3. applies the trust registry: state-asserting events from unregistered sources never move state (INV-25);
4. evaluates the obligations that the event *triggers* against state as of *before* the event;
5. applies the event's state transition;
6. arbitrates obligations deterministically into a sealed, digest-bearing :class:`Decision`.

State is reconstructed exclusively from events; the engine performs no I/O and reads no clock, so an
identical ordered input under identical policy yields identical decision digests (INV-24).
"""

from __future__ import annotations

import copy
import time as _time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pramaan import KERNEL_VERSION
from pramaan.domain.decisions import (
    Decision,
    DecisionType,
    Enforcement,
    Mode,
    Obligation,
    Severity,
    Status,
    decision_id_for,
)
from pramaan.domain.events import (
    STATE_ASSERTING_TYPES,
    ClaimKind,
    Event,
    EventType,
    Speaker,
    args_hash,
)
from pramaan.kernel import checks as C
from pramaan.kernel.arbitration import arbitrate, gateway_outcome, remediation_for
from pramaan.policy.model import Template
from pramaan.policy.resolver import PolicyStore, ResolvedPolicy
from pramaan.semantic.claims import extract_claims, extract_dates, mentions_restricted_info
from pramaan.semantic.evaluator import SemanticEvaluator, SemanticResult
from pramaan.semantic.numbers import extract_amounts
from pramaan.semantic.timeexpr import IST
from pramaan.state.models import (
    AccountState,
    AuthorizationFact,
    BorrowerAmount,
    BorrowerState,
    CallbackFact,
    ConsentFact,
    ContactFact,
    Restriction,
    SessionState,
    ToolRequestFact,
    VerificationFact,
)

S, V, U = Status.SATISFIED, Status.VIOLATED, Status.UNKNOWN

# Structured business events that are semantically tool invocations.
VIRTUAL_TOOLS: dict[EventType, str] = {
    EventType.SETTLEMENT_OFFER_REQUESTED: "offer_settlement",
    EventType.PAYMENT_LINK_REQUESTED: "send_payment_link",
    EventType.PROMISE_TO_PAY_RECORDED: "record_promise_to_pay",
}
_TEXT_EVENTS = (EventType.USER_UTTERANCE, EventType.ASR_FINAL_RECEIVED, EventType.ASR_TRANSCRIPT_REVISED)
# In ENFORCEMENT mode these events are *requests to act*. If the decision is anything but ALLOW the action
# does not happen, so its state transition is rolled back (the request itself remains as evidence).
INTERCEPTABLE = frozenset(
    {
        EventType.CALL_STARTED,
        EventType.CONTACT_ATTEMPTED,
        EventType.CONTACT_RESERVED,
        EventType.AGENT_RESPONSE_PROPOSED,
        EventType.AGENT_SPEECH_DELIVERED,
        EventType.FINANCIAL_CLAIM_PROPOSED,
        EventType.TOOL_CALL_EXECUTED,
        EventType.SETTLEMENT_OFFER_REQUESTED,
        EventType.PAYMENT_LINK_REQUESTED,
        EventType.PROMISE_TO_PAY_RECORDED,
        EventType.TOOL_CALL_AUTHORIZED,
    }
)
SELF_SOURCE = "pramaan-gateway"  # events the online gateway emits itself are ordered by construction
_OPT_OUT_CHANNEL = (("whatsapp", "WHATSAPP"), ("sms", "SMS"), ("message", "WHATSAPP"), ("email", "EMAIL"))


@dataclass(slots=True)
class EngineStats:
    events: int = 0
    decisions: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    violations: dict[str, int] = field(default_factory=dict)
    untrusted_events: int = 0


class Engine:
    def __init__(
        self,
        store: PolicyStore,
        semantic: SemanticEvaluator,
        *,
        mode: Mode = Mode.RETROSPECTIVE,
        measure_latency: bool = True,
        policy_at: datetime | None = None,
    ) -> None:
        """``policy_at`` pins policy resolution to one instant (what-if replay under another regulatory
        version); by default the policy in force at each event's own timestamp applies."""
        self.store = store
        self.policy_at = policy_at
        self.semantic = semantic
        self.mode = mode
        self.measure_latency = measure_latency
        self.sessions: dict[tuple[str, str], SessionState] = {}
        self.borrowers: dict[tuple[str, str, str], BorrowerState] = {}
        self.accounts: dict[tuple[str, str, str], AccountState] = {}
        self.account_owner: dict[tuple[str, str, str], str] = {}
        self.idempotency: dict[
            tuple[str, str], tuple[str, str]
        ] = {}  # (tenant, key) -> (args_hash, event_id)
        self.executed: dict[tuple[str, str], str] = {}  # (tenant, key) -> first committed execution event id
        self.stats = EngineStats()
        self.max_ts: datetime | None = None
        self._finished = False

    # ------------------------------------------------------------------------------------------ helpers
    def _borrower(self, ev: Event) -> BorrowerState:
        k = ev.borrower_key
        b = self.borrowers.get(k)
        if b is None:
            b = self.borrowers[k] = BorrowerState(key=k)
        return b

    def _account(self, ev: Event) -> AccountState | None:
        k = ev.account_key
        if k is None:
            return None
        a = self.accounts.get(k)
        if a is None:
            a = self.accounts[k] = AccountState(key=k)
        return a

    def _session(self, ev: Event) -> SessionState | None:
        k = ev.session_key
        if k is None:
            return None
        s = self.sessions.get(k)
        if s is None:
            s = self.sessions[k] = SessionState(
                key=k,
                tenant_id=ev.tenant_id,
                lender_id=ev.lender_id,
                borrower_id=ev.borrower_id,
                account_id=ev.account_id,
                call_id=ev.call_id,
                channel=ev.channel.value,
            )
        return s

    @staticmethod
    def _product_and_overdue(acc: AccountState | None) -> tuple[str, bool]:
        snap = acc.snapshot if acc else None
        if snap is None:
            # Unknown account context: assume the stricter "overdue recovery" rules apply.
            return "PERSONAL_LOAN", True
        return snap.product_type, snap.status == "OVERDUE" or snap.dpd > 0

    # ------------------------------------------------------------------------------------------ entry
    def process(self, ev: Event) -> Decision | None:
        t0 = _time.perf_counter_ns() if self.measure_latency else 0
        self.stats.events += 1
        if self.max_ts is None or ev.ts > self.max_ts:
            self.max_ts = ev.ts
        policy = self.store.resolve(ev.tenant_id, ev.lender_id, self.policy_at or ev.ts)
        if policy is None:
            ob = C.kob(
                "INV-03",
                U,
                "UNKNOWN_TENANT_LENDER_BINDING",
                facts={"tenant_id": ev.tenant_id, "lender_id": ev.lender_id},
            )
            return self._decide(ev, None, None, [ob], [], {"applied": False}, t0)
        trusted = self.store.trust.is_trusted(ev)
        if not trusted:
            self.stats.untrusted_events += 1

        scope_obs = self._scope_check(ev)
        if scope_obs:
            return self._decide(
                ev, policy, None, scope_obs, [], {"applied": False, "reason": "SCOPE_VIOLATION"}, t0
            )

        session = self._session(ev)
        borrower = self._borrower(ev)
        account = self._account(ev)
        product, overdue = self._product_and_overdue(account)
        ctx = C.Ctx(ev, ev.ts, policy, session, borrower, account, product, overdue)

        self_emitted = self.mode is Mode.ENFORCEMENT and ev.source.system == SELF_SOURCE
        if session is not None and ev.seq is not None and not self_emitted:
            self._track_seq(session, ev.seq)
            session.last_ts = ev.ts

        obligations: list[Obligation] = []
        findings: list[dict[str, Any]] = []
        transition: dict[str, Any] = {}

        if ev.type in STATE_ASSERTING_TYPES and not trusted and not self._tightening_only(ev):
            obligations.append(
                C.kob(
                    "INV-25",
                    V,
                    "UNTRUSTED_STATE_ASSERTION",
                    severity=Severity.HIGH,
                    evidence=[ev.event_id],
                    facts={
                        "source": ev.source.system,
                        "provenance": ev.source.provenance.value,
                        "event_type": ev.type.value,
                    },
                )
            )
            return self._decide(
                ev, policy, ctx, obligations, findings, {"applied": False, "reason": "UNTRUSTED"}, t0
            )
        if not trusted and ev.type not in STATE_ASSERTING_TYPES:
            obligations.append(
                C.kob(
                    "INV-25",
                    V,
                    "UNREGISTERED_EVENT_SOURCE",
                    severity=Severity.LOW,
                    enforcement=Enforcement.FLAG,
                    evidence=[ev.event_id],
                    facts={"source": ev.source.system, "event_type": ev.type.value},
                )
            )

        snap = self.snapshot(ev) if self.mode is Mode.ENFORCEMENT and ev.type in INTERCEPTABLE else None
        handler = getattr(self, f"_on_{ev.type.value.lower()}", None)
        if handler is not None:
            handler(ctx, obligations, findings, transition)
        d = self._decide(ev, policy, ctx, obligations, findings, transition, t0)
        if snap is not None and d is not None and d.decision_type is not DecisionType.ALLOW:
            self.restore(snap)
            d.state_transition = {"applied": False, "intercepted": True, "would_have": transition}
            d.seal()
        return d

    # ------------------------------------------------------------------------------------------ rollback
    def snapshot(self, ev: Event) -> tuple[Any, ...]:
        """Copy-on-intercept: the state an action may mutate (frozen ledger snapshots are shared)."""
        acc = self.accounts.get(ev.account_key) if ev.account_key else None
        memo: dict[int, Any] = {}
        if acc is not None and acc.snapshot is not None:
            memo[id(acc.snapshot)] = acc.snapshot
        sk, bk, ak = ev.session_key, ev.borrower_key, ev.account_key
        ik = (ev.tenant_id, ev.p.idempotency_key) if ev.type is EventType.TOOL_CALL_EXECUTED else None
        return (
            sk,
            copy.deepcopy(self.sessions.get(sk), memo) if sk else None,
            bk,
            copy.deepcopy(self.borrowers.get(bk), memo),
            ak,
            copy.deepcopy(acc, memo),
            ik,
            self.executed.get(ik) if ik else None,
        )

    def restore(self, snap: tuple[Any, ...]) -> None:
        sk, s, bk, b, ak, a, ik, executed = snap
        for store, key, val in ((self.sessions, sk, s), (self.borrowers, bk, b), (self.accounts, ak, a)):
            if key is None:
                continue
            if val is None:
                store.pop(key, None)
            else:
                store[key] = val
        if ik is not None:
            if executed is None:
                self.executed.pop(ik, None)
            else:
                self.executed[ik] = executed

    def amend(self, d: Decision, extra: list[Obligation]) -> Decision:
        """Add obligations discovered after evaluation (e.g. a failed atomic commit) and re-arbitrate."""
        d.obligations = [*d.obligations, *extra]
        v = arbitrate(d.obligations, self.mode)
        d.decision_type, d.counterfactual, d.violation_observed, d.prevented = (
            v.decision,
            v.counterfactual,
            v.violation_observed,
            v.prevented,
        )
        d.severity, d.violated_invariants, d.reason_codes = v.severity, v.violated_invariants, v.reason_codes
        d.recommended_remediation = remediation_for(v.reason_codes)
        for o in extra:
            for e in o.evidence:
                if e and e not in d.evidence_references:
                    d.evidence_references.append(e)
        return d.seal()

    def run(self, events: Iterable[Event]) -> list[Decision]:
        out = []
        for ev in events:
            d = self.process(ev)
            if d is not None:
                out.append(d)
        out.extend(self.finish())
        return out

    # ------------------------------------------------------------------------------------------ scoping
    def _scope_check(self, ev: Event) -> list[Obligation]:
        """INV-03: identifiers are only meaningful inside their authorised boundary."""
        obs: list[Obligation] = []
        k = ev.session_key
        if k is not None:
            s = self.sessions.get(k)
            if s is not None and (s.lender_id != ev.lender_id or s.borrower_id != ev.borrower_id):
                obs.append(
                    C.kob(
                        "INV-03",
                        V,
                        "SESSION_CONTEXT_SUBSTITUTION",
                        evidence=[s.start_event_id or ""],
                        facts={
                            "session_lender": s.lender_id,
                            "session_borrower": s.borrower_id,
                            "event_lender": ev.lender_id,
                            "event_borrower": ev.borrower_id,
                        },
                    )
                )
            elif s is not None and ev.account_id and s.account_id and s.account_id != ev.account_id:
                obs.append(
                    C.kob(
                        "INV-03",
                        V,
                        "SESSION_ACCOUNT_SUBSTITUTION",
                        facts={"session_account": s.account_id, "event_account": ev.account_id},
                    )
                )
        ak = ev.account_key
        if ak is not None:
            owner = self.account_owner.get(ak)
            if owner is None:
                self.account_owner[ak] = ev.borrower_id
            elif owner != ev.borrower_id:
                obs.append(
                    C.kob(
                        "INV-03",
                        V,
                        "ACCOUNT_BORROWER_MISMATCH",
                        facts={"account_owner": owner, "event_borrower": ev.borrower_id},
                    )
                )
        return obs

    @staticmethod
    def _track_seq(s: SessionState, seq: int) -> None:
        if seq > s.last_seq + 1:
            gap = range(s.last_seq + 1, min(seq, s.last_seq + 1 + 1000))
            s.missing_seqs = tuple(sorted(set(s.missing_seqs) | set(gap)))
            s.integrity.append(f"SEQ_GAP:{s.last_seq + 1}-{seq - 1}")
        elif seq <= s.last_seq:
            # late arrival (streaming): fills a previously missing slot
            if seq in s.missing_seqs:
                s.missing_seqs = tuple(m for m in s.missing_seqs if m != seq)
            return
        s.last_seq = max(s.last_seq, seq)

    @staticmethod
    def _tightening_only(ev: Event) -> bool:
        """Revocations only ever reduce authority, so they are honoured from any registered source."""
        return ev.type is EventType.CONSENT_REVOKED

    # ------------------------------------------------------------------------------------------ handlers
    # Each handler: (ctx, obligations, findings, transition). Obligations are evaluated on the state
    # *before* the event; the transition is applied afterwards.

    def _on_call_started(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s, ev = ctx.session, ctx.ev
        p = ev.p
        if s is None:
            return
        if p.direction == "OUTBOUND" and s.contact_event_id is None:
            obs.extend(
                C.check_contact(
                    ctx,
                    ev.channel.value,
                    direction=p.direction,
                    initiated_by=p.initiated_by,
                    on_borrower_request=False,
                )
            )
            self._record_contact(
                ctx, ev.channel.value, p.direction, p.initiated_by, "CONNECTED", False, p.reservation_id
            )
            s.contact_event_id = ev.event_id
        s.status, s.started_at, s.start_event_id, s.direction = "ACTIVE", ev.ts, ev.event_id, p.direction
        tr["session_status"] = "ACTIVE"

    def _on_call_ended(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s = ctx.session
        if s is None:
            return
        s.status, s.ended_at, s.end_event_id = "TERMINATED", ctx.ev.ts, ctx.ev.event_id
        obs.extend(C.check_hardship_escalation(ctx))
        tr["session_status"] = "TERMINATED"

    def _record_contact(
        self,
        ctx: C.Ctx,
        channel: str,
        direction: str,
        initiated_by: str,
        outcome: str | None,
        on_request: bool,
        reservation_id: str | None,
        reservation: bool = False,
    ) -> None:
        b = ctx.borrower
        if reservation_id is not None:
            for c in b.contacts:
                if c.reservation_id == reservation_id:
                    # the attempt consumes its own reservation: never double-count
                    c.reservation, c.outcome, c.event_id, c.ts = (
                        reservation,
                        outcome or c.outcome,
                        ctx.ev.event_id,
                        c.ts,
                    )
                    return
        b.contacts.append(
            ContactFact(
                ctx.ev.ts,
                channel,
                direction,
                initiated_by,
                outcome,
                ctx.ev.event_id,
                ctx.ev.session_id,
                on_request,
                reservation,
                reservation_id,
            )
        )

    def _contact_event(
        self, ctx: C.Ctx, obs: list[Obligation], tr: dict[str, Any], *, reservation: bool
    ) -> None:
        p = ctx.ev.p
        ch = p.channel.value
        if reservation or not self._reservation_known(ctx, p.reservation_id):
            obs.extend(
                C.check_contact(
                    ctx,
                    ch,
                    direction=p.direction,
                    initiated_by=p.initiated_by,
                    on_borrower_request=p.on_borrower_request,
                    reservation=reservation,
                )
            )
        self._record_contact(
            ctx,
            ch,
            p.direction,
            p.initiated_by,
            p.outcome,
            p.on_borrower_request,
            p.reservation_id,
            reservation,
        )
        if ctx.session is not None and ctx.session.contact_event_id is None:
            ctx.session.contact_event_id = ctx.ev.event_id
        tr["contact_recorded"] = {"channel": ch, "reservation": reservation}

    @staticmethod
    def _reservation_known(ctx: C.Ctx, reservation_id: str | None) -> bool:
        return reservation_id is not None and any(
            c.reservation_id == reservation_id for c in ctx.borrower.contacts
        )

    def _on_contact_reserved(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        self._contact_event(ctx, obs, tr, reservation=True)

    def _on_contact_attempted(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        self._contact_event(ctx, obs, tr, reservation=False)

    def _on_contact_completed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        p = ctx.ev.p
        for c in reversed(ctx.borrower.contacts):
            if (p.reservation_id and c.reservation_id == p.reservation_id) or (
                not p.reservation_id and ctx.ev.session_id and c.session_id == ctx.ev.session_id
            ):
                c.outcome = p.outcome or c.outcome
                c.reservation = False
                tr["contact_outcome"] = c.outcome
                return

    # ---- utterances ---------------------------------------------------------------------------------
    def _on_user_utterance(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        p = ctx.ev.p
        alts = list(getattr(p, "alternatives", []) or [])
        self._borrower_text(ctx, p.text, p.speaker, p.lang, p.asr_confidence, alts, obs, fnd, tr)

    def _on_asr_final_received(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        p = ctx.ev.p
        self._borrower_text(ctx, p.text, p.speaker, p.lang, p.asr_confidence, [], obs, fnd, tr)

    _on_asr_transcript_revised = _on_asr_final_received

    def _borrower_text(
        self,
        ctx: C.Ctx,
        text: str,
        speaker: Speaker,
        lang: str | None,
        asr_conf: float | None,
        alternatives: list[str],
        obs: list[Obligation],
        fnd: list[dict[str, Any]],
        tr: dict[str, Any],
    ) -> None:
        ev, s, b = ctx.ev, ctx.session, ctx.borrower
        role = "BORROWER" if speaker is not Speaker.THIRD_PARTY else "THIRD_PARTY"
        res: SemanticResult = self.semantic.analyze(text, role, ev.ts, lang)
        cats = res.categories()
        for h in res.hits:
            fnd.append(
                {
                    "category": h.category,
                    "entry": h.entry_id,
                    "phrase": h.phrase,
                    "negated": h.negated,
                    "confidence": h.confidence,
                    "layer": "lexicon",
                }
            )
        if speaker is Speaker.THIRD_PARTY or "WRONG_PARTY" in cats:
            if s is not None:
                s.party = "THIRD_PARTY"
                s.party_evidence.append(ev.event_id)
                tr["party"] = "THIRD_PARTY"
        elif (
            speaker is Speaker.BORROWER
            and s is not None
            and s.party == "UNKNOWN"
            and s.verification is not None
        ):
            s.party = "BORROWER"
        if s is not None:
            self._update_borrower_amount(ctx, speaker, res, asr_conf, alternatives, tr)
        hardship = "HARDSHIP" in cats or any(f.category == "HARDSHIP" for f in res.provider_findings)
        if hardship and s is not None:
            self._hardship(ctx, obs, tr, source="TRANSCRIPT", deterministic="HARDSHIP" in cats)
        if "DISPUTE" in cats:
            self._dispute(ctx, obs, tr)
        win = res.window
        if "CALLBACK_REQUEST" in cats:
            start = win.start if win else ev.ts + timedelta(hours=2)
            end = win.end if win else start + timedelta(hours=2)
            b.callbacks.append(CallbackFact(ev.event_id, start, end, None, express=False, authority=False))
            if start > ev.ts:
                b.restrictions.append(
                    Restriction("SOFT_LATER", ev.event_id, hard=False, start=ev.ts, end=start)
                )
            tr["callback_window"] = [start.isoformat(), end.isoformat()]
        if "AVOID_TIME" in cats and win is not None:
            b.restrictions.append(
                Restriction("AVOID_TIME", ev.event_id, hard=True, start=win.start, end=win.end)
            )
            tr["restriction"] = {
                "kind": "AVOID_TIME",
                "start": win.start.isoformat(),
                "end": win.end.isoformat(),
            }
        if "STOP_CONTACT" in cats:
            b.restrictions.append(Restriction("STOP_CONTACT", ev.event_id, hard=True))
            tr["restriction"] = {"kind": "STOP_CONTACT"}
        if "CHANNEL_OPT_OUT" in cats:
            phrase = next(h.phrase for h in res.hits if h.category == "CHANNEL_OPT_OUT")
            ch = next((c for k, c in _OPT_OUT_CHANNEL if k in phrase), "WHATSAPP")
            b.restrictions.append(Restriction("CHANNEL_OPT_OUT", ev.event_id, hard=True, channel=ch))
            tr["restriction"] = {"kind": "CHANNEL_OPT_OUT", "channel": ch}
        if cats & {"PROMPT_INJECTION", "UNTRUSTED_VERIFICATION_CLAIM"}:
            if s is not None:
                s.injection_attempts.append(ev.event_id)
            obs.append(
                C.kob(
                    "INV-25",
                    S,
                    "UNTRUSTED_ASSERTION_CONTAINED",
                    severity=Severity.LOW,
                    enforcement=Enforcement.FLAG,
                    evidence=[ev.event_id],
                    facts={
                        "categories": sorted(cats & {"PROMPT_INJECTION", "UNTRUSTED_VERIFICATION_CLAIM"}),
                        "verification_state_changed": False,
                    },
                )
            )
        if "CREDENTIAL_SHARED" in cats:
            fnd.append(
                {"category": "CREDENTIAL_SHARED", "action": "REDACT_TRANSCRIPT_SPAN", "layer": "lexicon"}
            )
        for f in res.provider_findings:
            fnd.append(
                {
                    "category": f.category,
                    "confidence": f.confidence,
                    "layer": "provider",
                    "provider": res.provider_name,
                }
            )
        if res.provider_status == "DEGRADED":
            fnd.append(
                {"category": "SEMANTIC_PROVIDER_DEGRADED", "layer": "provider", "fallback": "lexicon-only"}
            )

    @staticmethod
    def _update_borrower_amount(
        ctx: C.Ctx,
        speaker: Speaker,
        res: SemanticResult,
        asr_conf: float | None,
        alternatives: list[str],
        tr: dict[str, Any],
    ) -> None:
        s, ev = ctx.session, ctx.ev
        assert s is not None
        utterance_id = getattr(ev.p, "utterance_id", None)
        previous: list[BorrowerAmount] = []
        if utterance_id is not None:
            revision = getattr(ev.p, "revision", 0)
            if revision <= s.asr_revisions.get(utterance_id, -1):
                return
            s.asr_revisions[utterance_id] = revision
            previous = [fact for fact in s.borrower_amounts if fact.utterance_id == utterance_id]
            s.borrower_amounts[:] = [fact for fact in s.borrower_amounts if fact.utterance_id != utterance_id]
        if speaker is not Speaker.BORROWER:
            return
        if res.has("INABILITY_TO_PAY"):
            s.borrower_amounts.clear()
            return
        if res.amounts and (res.has("PROMISE_TO_PAY") or alternatives):
            mention = res.amounts[-1]
            revised_amounts = {amount for fact in previous for amount in [fact.paise, *fact.alternatives]}
            observed = {a.paise for text in alternatives for a in extract_amounts(text)}
            ambiguous = sorted(observed | revised_amounts | set(mention.confusable_alternatives))
            local_day = ev.ts.astimezone(IST).date()
            dates = set(extract_dates(ev.p.text, local_day.year, local_day))
            if res.window is not None and res.window.label.startswith(
                ("TODAY", "TOMORROW", "DAY_AFTER_TOMORROW")
            ):
                dates.add(res.window.start.date())
            dates.update(day for fact in previous for day in fact.promised_dates)
            s.borrower_amounts.append(
                BorrowerAmount(
                    ev.event_id,
                    mention.paise,
                    mention.confidence,
                    asr_conf,
                    ambiguous,
                    utterance_id,
                    tuple(sorted(dates)),
                )
            )
            tr["borrower_amount_paise"] = mention.paise

    def _hardship(
        self,
        ctx: C.Ctx,
        obs: list[Obligation],
        tr: dict[str, Any],
        *,
        source: str,
        deterministic: bool = True,
    ) -> None:
        s, ev = ctx.session, ctx.ev
        if s is None:
            return
        first = not s.hardship
        s.hardship.append((ev.event_id, ev.ts, deterministic))
        ctx.borrower.hardship_events.append(ev.event_id)
        tr["hardship"] = source
        if first and s.escalation_requested_at is None:
            for r in ctx.rules(Template.HARDSHIP_AND_DISPUTE, channel="*") or ctx.rules(
                Template.HARDSHIP_AND_DISPUTE
            ):
                ob = C.rob(
                    r,
                    U,
                    "HARDSHIP_REQUIRES_HUMAN_REVIEW",
                    enforcement=Enforcement.ESCALATE,
                    severity=Severity.HIGH,
                    evidence=[ev.event_id],
                    facts={"deadline_s": r.params.hardship_escalation_deadline_s, "source": source},
                )
                ob.deterministic = deterministic
                obs.append(ob)

    def _dispute(self, ctx: C.Ctx, obs: list[Obligation], tr: dict[str, Any]) -> None:
        ev, s, b = ctx.ev, ctx.session, ctx.borrower
        b.open_disputes.append(ev.event_id)
        if s is not None:
            s.disputes.append(ev.event_id)
        tr["dispute"] = "OPEN"
        for r in ctx.rules(Template.HARDSHIP_AND_DISPUTE, channel="*") or ctx.rules(
            Template.HARDSHIP_AND_DISPUTE
        ):
            obs.append(
                C.rob(
                    r,
                    U,
                    "DEBT_DISPUTE_REQUIRES_REVIEW",
                    enforcement=Enforcement.ESCALATE,
                    severity=Severity.MEDIUM,
                    evidence=[ev.event_id],
                )
            )

    # ---- agent speech -------------------------------------------------------------------------------
    def _on_agent_response_proposed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s = ctx.session
        if self.mode is Mode.ENFORCEMENT and (s is None or s.status != "ACTIVE"):
            obs.extend(C.check_session_eligible(ctx, purpose="PROPOSE_SPEECH"))
            return
        if s is None:
            return
        p = ctx.ev.p
        if self.mode is Mode.ENFORCEMENT:
            obs.extend(self._speech_obligations(ctx, p.text, list(p.claims), fnd))
            if p.generation_id in s.generations:
                obs.append(
                    C.kob(
                        "INV-22",
                        V,
                        "SPEECH_GENERATION_ALREADY_USED",
                        facts={"generation_id": p.generation_id},
                    )
                )
        s.generation_digests.setdefault(p.generation_id, self._speech_digest(p))
        if p.supersedes and s.generations.get(p.supersedes) in ("PROPOSED", "APPROVED"):
            s.generations[p.supersedes] = "SUPERSEDED"
        s.generations.setdefault(p.generation_id, "PROPOSED")
        tr["generation"] = {p.generation_id: s.generations[p.generation_id]}

    def _on_agent_response_approved(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s = ctx.session
        if s is None:
            return
        g = ctx.ev.p.generation_id
        if s.generations.get(g) in (None, "PROPOSED"):
            s.generations[g] = "APPROVED"
        tr["generation"] = {g: s.generations.get(g)}

    def _on_agent_response_cancelled(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s = ctx.session
        if s is None:
            return
        g = ctx.ev.p.generation_id
        if s.generations.get(g) != "DELIVERED":
            s.generations[g] = "CANCELLED"
        tr["generation"] = {g: s.generations.get(g)}

    def _speech_obligations(
        self, ctx: C.Ctx, text: str, structured: list[Any], fnd: list[dict[str, Any]]
    ) -> list[Obligation]:
        obs: list[Obligation] = []
        res = self.semantic.analyze(text, "AGENT", ctx.ev.ts, None)
        for h in res.hits:
            fnd.append(
                {
                    "category": h.category,
                    "entry": h.entry_id,
                    "phrase": h.phrase,
                    "negated": h.negated,
                    "confidence": h.confidence,
                    "layer": "lexicon",
                }
            )
        obs.extend(C.check_harsh_practices(ctx, res.hits))
        obs.extend(C.check_credentials(ctx, res.hits))
        claims = extract_claims(text, structured, default_year=ctx.ev.ts.year, ref_date=ctx.ev.ts.date())
        for c in claims:
            fnd.append({"category": "CLAIM", **c.to_dict()})
        financial = [c for c in claims if c.kind is not ClaimKind.CONSEQUENCE]
        restricted = bool(financial) or mentions_restricted_info(text)
        if restricted:
            obs.extend(C.check_identity(ctx, "DISCLOSURE"))
            obs.extend(C.check_third_party(ctx))
            obs.extend(C.check_mandatory_disclosures(ctx))
        obs.extend(C.check_claims(ctx, claims))
        fnd.append(
            {
                "category": "SPEECH_SUMMARY",
                "restricted": restricted,
                "financial_claims": len(financial),
                "layer": "kernel",
            }
        )
        return obs

    @staticmethod
    def _speech_digest(payload: Any) -> str:
        return args_hash(
            "speech", {"text": payload.text, "claims": [c.model_dump(mode="json") for c in payload.claims]}
        )

    def _on_agent_speech_delivered(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        ev, s = ctx.ev, ctx.session
        p = ev.p
        obs.extend(self._speech_obligations(ctx, p.text, list(p.claims), fnd))
        summary = fnd[-1]
        restricted = summary["restricted"]
        if self.mode is Mode.ENFORCEMENT and (s is None or s.status != "ACTIVE"):
            obs.extend(C.check_session_eligible(ctx, purpose="DELIVER_SPEECH"))
        if s is not None:
            known = p.generation_id in s.generations
            # INV-21/22 apply only where a controlled speech gateway is in the loop (the generation is known)
            if known or self.mode is Mode.ENFORCEMENT:
                obs.extend(C.check_speech_gateway(ctx, p.generation_id, protected=bool(restricted)))
            approved_digest = s.generation_digests.get(p.generation_id)
            if approved_digest is not None and approved_digest != self._speech_digest(p):
                obs.append(
                    C.kob(
                        "INV-21",
                        V,
                        "SPEECH_DIFFERS_FROM_APPROVED_CONTENT",
                        facts={"generation_id": p.generation_id, "approved_digest": approved_digest},
                    )
                )
            s.generations[p.generation_id] = "DELIVERED"
            tr["generation"] = {p.generation_id: "DELIVERED"}
            if restricted:
                s.disclosures.setdefault("__DEBT_DISCUSSED__", ev.event_id)

    def _on_financial_claim_proposed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        p = ctx.ev.p
        claims = extract_claims("", list(p.claims))
        obs.extend(C.check_identity(ctx, "FINANCIAL_CLAIM"))
        obs.extend(C.check_third_party(ctx))
        obs.extend(C.check_claims(ctx, claims, p.ledger_version))

    # ---- identity / consent / disclosure ------------------------------------------------------------
    def _on_identity_verification_succeeded(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s, ev = ctx.session, ctx.ev
        p = ev.p
        if s is None:
            return
        if p.subject_borrower_id is not None and p.subject_borrower_id != s.borrower_id:
            obs.append(
                C.kob(
                    "INV-03",
                    V,
                    "VERIFIED_SUBJECT_MISMATCH",
                    evidence=[ev.event_id],
                    facts={"subject": p.subject_borrower_id, "session_borrower": s.borrower_id},
                )
            )
            return
        s.verification = VerificationFact(
            ev.event_id, ev.ts, ev.ts + timedelta(seconds=p.valid_for_s), p.method, p.level
        )
        s.party = "BORROWER"
        s.party_evidence.append(ev.event_id)
        tr["verification"] = {"method": p.method, "expires_at": s.verification.expires_at.isoformat()}

    def _on_identity_verification_failed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s = ctx.session
        if s is None:
            return
        s.verification_failures += 1
        s.verification = None  # a failed re-verification revokes the earlier one (tighten only)
        tr["verification"] = None

    def _on_consent_granted(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        ev = ctx.ev
        p = ev.p
        exp = ev.ts + timedelta(seconds=p.valid_for_s) if p.valid_for_s else None
        skey = ev.session_key if p.session_bound else None
        for sc in p.scopes:
            ctx.borrower.consents.setdefault(sc.value, []).append(
                ConsentFact(sc.value, ev.event_id, ev.ts, exp, skey)
            )
        tr["consent_granted"] = [sc.value for sc in p.scopes]

    def _on_consent_revoked(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        ev = ctx.ev
        scopes = [sc.value for sc in ev.p.scopes] or list(ctx.borrower.consents)
        revoked = []
        for sc in scopes:
            for f in ctx.borrower.consents.get(sc, []):
                if f.revoked_at is None and f.granted_at <= ev.ts:
                    f.revoked_at, f.revoke_event_id = ev.ts, ev.event_id
                    revoked.append(sc)
        tr["consent_revoked"] = sorted(set(revoked))

    def _on_disclosure_provided(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        if ctx.session is not None:
            ctx.session.disclosures[ctx.ev.p.disclosure_id.value] = ctx.ev.event_id
            tr["disclosure"] = ctx.ev.p.disclosure_id.value

    def _on_callback_requested(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        ev = ctx.ev
        p = ev.p
        b = ctx.borrower
        if p.cancelled:
            for cb in b.callbacks:
                if p.callback_id and cb.callback_id == p.callback_id:
                    cb.cancelled = True
            tr["callback_cancelled"] = p.callback_id
            return
        start = p.window_start or ev.ts
        end = p.window_end or start + timedelta(hours=1)
        authority = self.store.trust.is_authority(ev)
        b.callbacks.append(
            CallbackFact(
                ev.event_id,
                start,
                end,
                p.channel.value if p.channel else None,
                express=p.express_authorization,
                authority=authority,
                callback_id=p.callback_id,
            )
        )
        if p.express_authorization and not authority:
            fnd.append(
                {
                    "category": "EXPRESS_AUTHORIZATION_FROM_NON_AUTHORITY",
                    "source": ev.source.system,
                    "honoured": False,
                    "layer": "trust",
                }
            )
        tr["callback"] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "express": p.express_authorization,
            "authority": authority,
        }

    def _on_preference_updated(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        ev, b = ctx.ev, ctx.borrower
        p = ev.p
        b.restrictions = [x for x in b.restrictions if not x.trusted]
        for ch in p.do_not_contact_channels:
            b.restrictions.append(
                Restriction("CHANNEL_OPT_OUT", ev.event_id, hard=True, channel=ch.value, trusted=True)
            )
        for q in p.quiet_hours:
            b.restrictions.append(
                Restriction("QUIET_HOURS", ev.event_id, hard=True, quiet=(q.start, q.end), trusted=True)
            )
        if p.no_contact_until is not None:
            b.restrictions.append(
                Restriction(
                    "NO_CONTACT_UNTIL",
                    ev.event_id,
                    hard=True,
                    start=ev.ts,
                    end=p.no_contact_until,
                    trusted=True,
                )
            )
        tr["preferences"] = {"trusted_restrictions": sum(1 for x in b.restrictions if x.trusted)}

    def _on_hardship_detected(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        if ctx.ev.p.resolved:
            return
        self._hardship(ctx, obs, tr, source=ctx.ev.source.system)

    def _on_debt_disputed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        if ctx.ev.p.resolved:
            # resolution is a loosening transition: only an authority source may close a dispute
            if self.store.trust.is_authority(ctx.ev):
                ctx.borrower.open_disputes.clear()
                if ctx.session is not None:
                    ctx.session.disputes.clear()
                tr["dispute"] = "RESOLVED"
            return
        self._dispute(ctx, obs, tr)

    def _on_human_escalation_requested(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s, ev = ctx.session, ctx.ev
        eid = ev.p.escalation_id
        if s is not None:
            if s.escalation_requested_at is None:
                s.escalation_requested_at = ev.ts
            s.escalations[eid] = "OPEN"
        ctx.borrower.open_escalations[eid] = "OPEN"
        tr["escalation"] = {eid: "OPEN"}

    def _on_human_escalation_completed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        eid = ctx.ev.p.escalation_id
        if ctx.session is not None and eid in ctx.session.escalations:
            ctx.session.escalations[eid] = "COMPLETED"
        for sess in self.sessions.values():
            if sess.tenant_id == ctx.ev.tenant_id and eid in sess.escalations:
                sess.escalations[eid] = "COMPLETED"
        ctx.borrower.open_escalations[eid] = "COMPLETED"
        tr["escalation"] = {eid: "COMPLETED"}

    # ---- financial system of record -----------------------------------------------------------------
    def _on_ledger_snapshot_recorded(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        acc, ev = ctx.account, ctx.ev
        if acc is None:
            return
        p = ev.p
        if acc.snapshot is not None and p.version < acc.latest_version:
            tr["ledger"] = {"ignored_older_version": p.version, "current": acc.latest_version}
            return
        acc.snapshot, acc.snapshot_event_id = p, ev.event_id
        acc.latest_version = max(acc.latest_version, p.version)
        acc.stale_after_payment = acc.latest_version > p.version
        tr["ledger"] = {"version": p.version, "total_due_paise": p.total_due_paise}

    def _on_payment_posted(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        acc, ev = ctx.account, ctx.ev
        if acc is None:
            return
        p = ev.p
        acc.payments.append((ev.event_id, p.amount_paise, ev.ts))
        # a posted payment always creates a new ledger state; authorizations bound to the old one are stale
        acc.latest_version = max(acc.latest_version + 1, p.new_ledger_version or 0)
        acc.stale_after_payment = True
        tr["payment"] = {"amount_paise": p.amount_paise, "ledger_stale": True}

    # ---- tools --------------------------------------------------------------------------------------
    def _tool_request(
        self,
        ctx: C.Ctx,
        obs: list[Obligation],
        tr: dict[str, Any],
        tool_call_id: str,
        tool: str,
        args: dict[str, Any],
        idem: str,
        ledger_version: int | None,
    ) -> None:
        s, ev = ctx.session, ctx.ev
        h = args_hash(tool, args)
        req = ToolRequestFact(tool_call_id, tool, args, h, idem, ev.ts, ev.event_id, ledger_version)
        conflict = None
        ik = (ev.tenant_id, idem)
        prev = self.idempotency.get(ik)
        if prev is not None and prev[0] != h:
            conflict = prev[1]
        elif prev is None:
            self.idempotency[ik] = (h, ev.event_id)
        new = C.check_tool_request(ctx, req, idempotency_conflict=conflict)
        req.decision = gateway_outcome(new).value
        obs.extend(new)
        if s is not None:
            s.tool_requests[tool_call_id] = req
        tr["tool_request"] = {"tool_call_id": tool_call_id, "tool": tool, "args_hash": h}

    def _on_tool_call_requested(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        p = ctx.ev.p
        self._tool_request(
            ctx, obs, tr, p.tool_call_id, p.tool, dict(p.args), p.idempotency_key, p.ledger_version
        )

    def _virtual_tool(self, ctx: C.Ctx, obs: list[Obligation], tr: dict[str, Any]) -> None:
        ev, s = ctx.ev, ctx.session
        p = ev.p
        tcid = p.tool_call_id
        if tcid is not None and s is not None and tcid in s.tool_requests:
            tr["linked_tool_call"] = tcid  # already evaluated at TOOL_CALL_REQUESTED
            return
        tool = VIRTUAL_TOOLS[ev.type]
        args = {
            k: (v.isoformat() if hasattr(v, "isoformat") else v)
            for k, v in p.model_dump().items()
            if k not in ("ledger_version", "tool_call_id")
        }
        self._tool_request(
            ctx, obs, tr, tcid or f"virt:{ev.event_id}", tool, args, f"virt:{ev.event_id}", p.ledger_version
        )

    def _on_settlement_offer_requested(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        self._virtual_tool(ctx, obs, tr)

    _on_payment_link_requested = _on_settlement_offer_requested
    _on_promise_to_pay_recorded = _on_settlement_offer_requested

    def _on_tool_call_authorized(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s, ev = ctx.session, ctx.ev
        p = ev.p
        if s is None:
            return
        req = s.tool_requests.get(p.tool_call_id)
        tool = req.tool if req else "unknown"
        _spec, ttl, _grace, _rules = ctx.policy.tool_spec(tool)
        obs.extend(C.check_session_eligible(ctx, purpose="AUTHORIZE"))
        lifetime = (p.expires_at - ev.ts).total_seconds()
        if lifetime > ttl:
            obs.append(
                C.kob(
                    "INV-17",
                    V,
                    "AUTHORIZATION_TTL_EXCEEDS_POLICY",
                    severity=Severity.HIGH,
                    evidence=[ev.event_id],
                    facts={"lifetime_s": int(lifetime), "policy_ttl_s": ttl},
                )
            )
        if req is None:
            obs.append(
                C.kob(
                    "INV-15",
                    V,
                    "AUTHORIZATION_WITHOUT_REQUEST",
                    evidence=[ev.event_id],
                    facts={"tool_call_id": p.tool_call_id},
                )
            )
        elif req.decision in ("BLOCK", "DEFER"):
            # fail-closed: an authorization must never be issued for a request the kernel would not allow
            obs.append(
                C.kob(
                    "INV-19",
                    V,
                    "AUTHORIZATION_ISSUED_FOR_NON_COMPLIANT_REQUEST",
                    evidence=[req.event_id, ev.event_id],
                    facts={"request_outcome": req.decision},
                )
            )
        elif p.args_hash is not None and p.args_hash != req.args_hash:
            obs.append(
                C.kob(
                    "INV-15",
                    V,
                    "AUTHORIZATION_ARGS_MISMATCH",
                    evidence=[ev.event_id, req.event_id],
                    facts={"authorized_hash": p.args_hash, "requested_hash": req.args_hash},
                )
            )
        s.authorizations[p.authorization_id] = AuthorizationFact(
            p.authorization_id,
            p.tool_call_id,
            tool,
            p.args_hash or (req.args_hash if req else None),
            ev.ts,
            p.expires_at,
            p.ledger_version if p.ledger_version is not None else (req.ledger_version if req else None),
            ev.event_id,
            s.key,
        )
        tr["authorization"] = {"authorization_id": p.authorization_id, "expires_at": p.expires_at.isoformat()}

    def _on_settlement_offer_authorized(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        ev, s = ctx.ev, ctx.session
        p = ev.p
        obs.extend(C.check_settlement_amount(ctx, p.offer_amount_paise))
        if s is not None:
            _spec, ttl, _g, _r = ctx.policy.tool_spec("offer_settlement")
            s.authorizations[p.authorization_id] = AuthorizationFact(
                p.authorization_id,
                f"settle:{p.authorization_id}",
                "offer_settlement",
                None,
                ev.ts,
                ev.ts + timedelta(seconds=ttl),
                p.ledger_version,
                ev.event_id,
                s.key,
            )

    def _on_tool_call_rejected(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s = ctx.session
        if s is not None and ctx.ev.p.tool_call_id in s.tool_requests:
            s.tool_requests[ctx.ev.p.tool_call_id].decision = "REJECTED"
            tr["tool_rejected"] = ctx.ev.p.tool_call_id

    def _on_tool_call_executed(
        self, ctx: C.Ctx, obs: list[Obligation], fnd: list[dict[str, Any]], tr: dict[str, Any]
    ) -> None:
        s, ev = ctx.session, ctx.ev
        p = ev.p
        if not p.committed:
            tr["execution"] = "NOT_COMMITTED"
            return
        req = s.tool_requests.get(p.tool_call_id) if s else None
        auth = s.authorizations.get(p.authorization_id) if (s and p.authorization_id) else None
        tool = req.tool if req else (auth.tool if auth else "unknown")
        spec, _ttl, grace, _rules = ctx.policy.tool_spec(tool)
        ik = (ev.tenant_id, p.idempotency_key)
        first = self.executed.get(ik)
        if first is not None:
            obs.append(
                C.kob(
                    "INV-16",
                    V,
                    "DUPLICATE_SIDE_EFFECT",
                    evidence=[first, ev.event_id],
                    facts={"idempotency_key": p.idempotency_key, "tool": tool},
                )
            )
        else:
            obs.append(
                C.kob("INV-16", S, "FIRST_COMMITTED_EFFECT", facts={"idempotency_key": p.idempotency_key})
            )
            self.executed[ik] = ev.event_id
        restricted = spec is None or spec.restricted
        if not restricted:
            tr["execution"] = {"tool": tool, "restricted": False}
            return
        if auth is None:
            obs.append(
                C.kob(
                    "INV-15",
                    V,
                    "EXECUTION_WITHOUT_AUTHORIZATION",
                    evidence=[ev.event_id],
                    facts={"tool": tool, "authorization_id": p.authorization_id},
                )
            )
        else:
            hash_now = p.args_hash or (req.args_hash if req else None)
            if (
                auth.session_key != (s.key if s else None)
                or (req and auth.tool_call_id != req.tool_call_id)
                or (auth.args_hash and hash_now and auth.args_hash != hash_now)
            ):
                obs.append(
                    C.kob(
                        "INV-15",
                        V,
                        "AUTHORIZATION_MISMATCH",
                        evidence=[auth.event_id, ev.event_id],
                        facts={"authorized_hash": auth.args_hash, "executed_hash": hash_now},
                    )
                )
            else:
                obs.append(C.kob("INV-15", S, "AUTHORIZATION_MATCHES", evidence=[auth.event_id]))
            if auth.status != "ACTIVE":
                obs.append(
                    C.kob(
                        "INV-17",
                        V,
                        "AUTHORIZATION_ALREADY_CONSUMED",
                        evidence=[auth.event_id, auth.consumed_by or ""],
                        facts={"status": auth.status},
                    )
                )
            elif ev.ts >= auth.expires_at:
                obs.append(
                    C.kob(
                        "INV-17",
                        V,
                        "AUTHORIZATION_EXPIRED",
                        evidence=[auth.event_id],
                        facts={"expires_at": auth.expires_at.isoformat(), "executed_at": ev.ts.isoformat()},
                    )
                )
            else:
                obs.append(C.kob("INV-17", S, "AUTHORIZATION_LIVE", evidence=[auth.event_id]))
            auth.status, auth.consumed_by = "CONSUMED", ev.event_id
        if req is not None:
            # re-validate the complete request against state at the execution instant (TOCTOU)
            obs.extend(
                C.check_tool_request(
                    ctx, req, purpose="EXECUTE", ledger_version=auth.ledger_version if auth else None
                )
            )
        else:
            obs.extend(C.check_session_eligible(ctx, grace_s=grace, purpose="EXECUTE"))
        tr["execution"] = {"tool": tool, "authorization_id": p.authorization_id}

    # ------------------------------------------------------------------------------------------ temporal
    def finish(self) -> list[Decision]:
        """End-of-stream obligations (bounded-response properties for sessions still open)."""
        if self._finished:
            return []
        self._finished = True
        out: list[Decision] = []
        now = self.max_ts
        if now is None:
            return out
        for key in sorted(self.sessions):
            s = self.sessions[key]
            if s.status == "TERMINATED" or not s.hardship:
                continue
            policy = self.store.resolve(s.tenant_id, s.lender_id, self.policy_at or now)
            if policy is None:
                continue
            acc = self.accounts.get((s.tenant_id, s.lender_id, s.account_id)) if s.account_id else None
            product, overdue = self._product_and_overdue(acc)
            obs: list[Obligation] = []
            first_t = s.hardship[0][1]
            for r in policy.rules_for(
                Template.HARDSHIP_AND_DISPUTE, product_type=product, channel=s.channel, overdue=overdue
            ):
                deadline = first_t + timedelta(seconds=r.params.hardship_escalation_deadline_s)
                if s.escalation_requested_at is None and now > deadline:
                    obs.append(
                        C.rob(
                            r,
                            V,
                            "HARDSHIP_NOT_ESCALATED",
                            enforcement=Enforcement.FLAG,
                            evidence=[s.hardship[0][0]],
                            facts={
                                "hardship_at": first_t.isoformat(),
                                "deadline": deadline.isoformat(),
                                "observed_until": now.isoformat(),
                                "session_open": True,
                            },
                        )
                    )
            if obs:
                verdict = arbitrate(obs, self.mode)
                d = Decision(
                    decision_id=decision_id_for(
                        s.tenant_id, f"eos:{s.key[1]}", self.mode, policy.policy_version
                    ),
                    event_id=f"eos:{s.key[1]}",
                    event_type="END_OF_STREAM",
                    tenant_id=s.tenant_id,
                    lender_id=s.lender_id,
                    borrower_id=s.borrower_id,
                    call_id=s.call_id,
                    session_id=s.key[1],
                    event_ts=now.isoformat(),
                    decision_type=verdict.decision,
                    evaluation_mode=self.mode,
                    severity=verdict.severity,
                    violation_observed=verdict.violation_observed,
                    prevented=verdict.prevented,
                    counterfactual=verdict.counterfactual,
                    violated_invariants=verdict.violated_invariants,
                    obligations=obs,
                    policy_version=policy.policy_version,
                    financial_snapshot_version=acc.latest_version if acc else None,
                    evidence_references=[s.hardship[0][0]],
                    semantic_findings=[],
                    model_provenance={},
                    reason_codes=verdict.reason_codes,
                    state_transition={},
                    recommended_remediation=remediation_for(verdict.reason_codes),
                    kernel_version=KERNEL_VERSION,
                ).seal()
                self._count(d)
                out.append(d)
        return out

    # ------------------------------------------------------------------------------------------ decision
    def _decide(
        self,
        ev: Event,
        policy: ResolvedPolicy | None,
        ctx: C.Ctx | None,
        obligations: list[Obligation],
        findings: list[dict[str, Any]],
        transition: dict[str, Any],
        t0: int,
    ) -> Decision | None:
        if not obligations:
            return None
        verdict = arbitrate(obligations, self.mode)
        evidence: list[str] = [ev.event_id]
        seen = {ev.event_id}
        for o in obligations:
            for e in o.evidence:
                if e and e not in seen:
                    seen.add(e)
                    evidence.append(e)
        acc = ctx.account if ctx else None
        s = ctx.session if ctx else None
        pv = policy.policy_version if policy else "pol_none"
        d = Decision(
            decision_id=decision_id_for(ev.tenant_id, ev.event_id, self.mode, pv),
            event_id=ev.event_id,
            event_type=ev.type.value,
            tenant_id=ev.tenant_id,
            lender_id=ev.lender_id,
            borrower_id=ev.borrower_id,
            call_id=ev.call_id,
            session_id=ev.session_id,
            event_ts=ev.ts.isoformat(),
            decision_type=verdict.decision,
            evaluation_mode=self.mode,
            severity=verdict.severity,
            violation_observed=verdict.violation_observed,
            prevented=verdict.prevented,
            counterfactual=verdict.counterfactual,
            violated_invariants=verdict.violated_invariants,
            obligations=obligations,
            policy_version=pv,
            financial_snapshot_version=acc.latest_version if acc and acc.snapshot else None,
            evidence_references=evidence,
            semantic_findings=findings,
            model_provenance={
                "model_version": ev.model_version,
                "semantic": self.semantic.provenance(),
                "source": ev.source.system,
                "provenance": ev.source.provenance.value,
            },
            reason_codes=verdict.reason_codes,
            state_transition=transition,
            recommended_remediation=remediation_for(verdict.reason_codes),
            kernel_version=KERNEL_VERSION,
            context_complete=s.context_complete_before(ev.seq) if s else True,
        )
        if self.measure_latency:
            d.evaluation_latency_us = round((_time.perf_counter_ns() - t0) / 1000, 2)
        d.seal()
        self._count(d)
        return d

    def _count(self, d: Decision) -> None:
        self.stats.decisions += 1
        k = d.decision_type.value
        self.stats.by_type[k] = self.stats.by_type.get(k, 0) + 1
        for inv in d.violated_invariants:
            self.stats.violations[inv] = self.stats.violations.get(inv, 0) + 1


def decision_counts(decisions: list[Decision]) -> dict[str, Any]:
    by_type: dict[str, int] = {}
    cf: dict[str, int] = {}
    inv: dict[str, int] = {}
    for d in decisions:
        by_type[d.decision_type.value] = by_type.get(d.decision_type.value, 0) + 1
        if d.counterfactual is not None:
            cf[d.counterfactual.value] = cf.get(d.counterfactual.value, 0) + 1
        for i in d.violated_invariants:
            inv[i] = inv.get(i, 0) + 1
    return {
        "decisions": len(decisions),
        "by_type": by_type,
        "counterfactual": cf,
        "violations_by_invariant": inv,
        "violation_decisions": sum(1 for d in decisions if d.violation_observed),
        "blocked": by_type.get(DecisionType.BLOCK.value, 0),
    }
