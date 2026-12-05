"""Mode B: the online safety gateway (simulated enforcement boundary).

The voice-agent orchestrator *asks*; the gateway *decides*. Restricted effects - releasing financial
speech, issuing an authorization, executing a tool, reserving a contact slot - happen only through it.

Evaluation is two-phase:

1. **Policy phase** - the shared kernel (:class:`Engine` in ENFORCEMENT mode) evaluates every obligation
   on the session / borrower / account state. Intercepted actions are rolled back unless ALLOWed.
2. **Commit phase** - cross-session facts (contact budget, single-use authorizations, idempotency,
   consent epoch, session termination, ledger version) are re-checked and committed atomically in
   :class:`SafetyDB`. A failed commit turns an ALLOW into a BLOCK and rolls the policy phase back.

The gateway never reads wall-clock time unless given a real clock: by default "now" is the event's own
timestamp, which makes every simulation replayable.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from hashlib import sha256
from typing import Any
from zoneinfo import ZoneInfo

from pramaan.audit.chain import AuditLog
from pramaan.domain.decisions import Decision, DecisionType, Enforcement, Mode, Severity, Status
from pramaan.domain.events import SCHEMA_VERSION, Event, EventType, args_hash
from pramaan.gateway.safety_db import Outcome, SafetyDB
from pramaan.kernel import checks as C
from pramaan.kernel.engine import SELF_SOURCE, Engine
from pramaan.policy.model import Template
from pramaan.policy.resolver import PolicyStore
from pramaan.semantic.evaluator import SemanticEvaluator

V = Status.VIOLATED

CAS_INVARIANT: dict[str, tuple[str, Enforcement]] = {
    "DUPLICATE_SIDE_EFFECT": ("INV-16", Enforcement.BLOCK),
    "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_ARGUMENTS": ("INV-16", Enforcement.BLOCK),
    "EXECUTION_WITHOUT_AUTHORIZATION": ("INV-15", Enforcement.BLOCK),
    "AUTHORIZATION_MISMATCH": ("INV-15", Enforcement.BLOCK),
    "AUTHORIZATION_ID_ALREADY_EXISTS": ("INV-15", Enforcement.BLOCK),
    "CONTACT_RESERVATION_MISMATCH": ("INV-20", Enforcement.BLOCK),
    "CONTACT_RESERVATION_ALREADY_COMMITTED": ("INV-20", Enforcement.BLOCK),
    "CONTACT_RESERVATION_RELEASED": ("INV-20", Enforcement.BLOCK),
    "AUTHORIZATION_ALREADY_CONSUMED": ("INV-17", Enforcement.BLOCK),
    "AUTHORIZATION_EXPIRED": ("INV-17", Enforcement.BLOCK),
    "CONSENT_REVOKED": ("INV-06", Enforcement.BLOCK),
    "ACTION_AFTER_SESSION_TERMINATION": ("INV-18", Enforcement.BLOCK),
    "SUPERSEDED_LEDGER_VERSION": ("INV-14", Enforcement.DEFER),
    "CHANNEL_CONTACT_BUDGET_EXCEEDED": ("INV-20", Enforcement.BLOCK),
    "TOTAL_CONTACT_BUDGET_EXCEEDED": ("INV-20", Enforcement.BLOCK),
}


@dataclass(slots=True)
class GatewayResult:
    decision: Decision | None
    emitted: list[Event] = field(default_factory=list)
    authorization_id: str | None = None
    commit: Outcome | None = None

    @property
    def allowed(self) -> bool:
        return self.decision is None or self.decision.decision_type is DecisionType.ALLOW


class Gateway:
    def __init__(
        self,
        store: PolicyStore,
        semantic: SemanticEvaluator,
        db: SafetyDB,
        *,
        clock: Callable[[Event], datetime] | None = None,
        audit: AuditLog | None = None,
        measure_latency: bool = True,
    ) -> None:
        self.store = store
        self.engine = Engine(store, semantic, mode=Mode.ENFORCEMENT, measure_latency=measure_latency)
        self.db = db
        self.clock = clock or (lambda ev: ev.ts)
        self.audit = audit
        self.decisions: list[Decision] = []
        self._n = 0
        self._grant_epochs: dict[tuple[str, str], int] = {}

    # -------------------------------------------------------------------------------------- plumbing
    def _gw_event(self, trigger: Event, etype: EventType, payload: dict[str, Any], at: datetime) -> Event:
        self._n += 1
        return Event.model_validate(
            {
                "schema_version": SCHEMA_VERSION,
                "event_id": f"gw.{self._n}.{trigger.event_id}"[:128],
                "tenant_id": trigger.tenant_id,
                "lender_id": trigger.lender_id,
                "borrower_id": trigger.borrower_id,
                "account_id": trigger.account_id,
                "call_id": trigger.call_id,
                "session_id": trigger.session_id,
                "seq": trigger.seq,
                "ts": at.isoformat(),
                "actor": {"id": "pramaan-gateway", "type": "SYSTEM"},
                "channel": trigger.channel.value,
                "type": etype.value,
                "payload": payload,
                "causation_id": trigger.event_id,
                "source": {"system": SELF_SOURCE, "provenance": "TRUSTED_SYSTEM"},
            }
        )

    def _record(self, d: Decision | None) -> None:
        if d is None:
            return
        self.decisions.append(d)
        if self.audit is not None:
            self.audit.append({"decision_digest": d.digest, "decision": d.to_dict()})

    def _feed(self, ev: Event, res: GatewayResult) -> None:
        res.emitted.append(ev)
        self._record(self.engine.process(ev))

    def _commit_failed(self, d: Decision, snap: tuple[Any, ...], out: Outcome) -> Decision:
        key = (d.tenant_id, d.session_id) if d.session_id is not None else None
        processed = self.engine.sessions.get(key) if key is not None else None
        self.engine.restore(snap)
        restored = self.engine.sessions.get(key) if key is not None else None
        if processed is not None and restored is not None:
            restored.last_seq = processed.last_seq
            restored.missing_seqs = processed.missing_seqs
            restored.last_ts = processed.last_ts
        inv, enf = CAS_INVARIANT.get(out.reason, ("INV-19", Enforcement.BLOCK))
        d = self.engine.amend(d, [C.kob(inv, V, out.reason, enforcement=enf, facts={"commit": out.detail})])
        d.state_transition = {"applied": False, "intercepted": True, "commit": out.reason}
        return d.seal()

    # -------------------------------------------------------------------------------------- entry
    def submit(self, ev: Event) -> GatewayResult:
        now = self.clock(ev)
        t = ev.type
        if t is EventType.TOOL_CALL_REQUESTED:
            res = self._request(ev, now)
        elif t is EventType.TOOL_CALL_EXECUTED:
            res = self._execute(ev, now)
        elif (
            t in (EventType.CONTACT_RESERVED, EventType.CONTACT_ATTEMPTED)
            and ev.p.direction == "OUTBOUND"
            and ev.p.initiated_by != "BORROWER"
        ):
            res = self._contact(ev, now)
        elif t is EventType.AGENT_RESPONSE_PROPOSED:
            res = self._propose(ev, now)
        else:
            d = self.engine.process(ev)
            res = GatewayResult(d)
            self._record(d)
            self._mirror(ev, d)
        return res

    def _mirror(self, ev: Event, d: Decision | None) -> None:
        """Propagate durable facts to the safety DB (so other workers observe them atomically)."""
        t = ev.type
        trusted = self.store.trust.is_trusted(ev)
        if t is EventType.CONSENT_REVOKED and (
            d is None or d.state_transition.get("reason") != "SCOPE_VIOLATION"
        ):
            self.db.revoke_consent(*ev.borrower_key, at=ev.ts)
        elif t is EventType.CONSENT_GRANTED and trusted and d is None:
            epoch = self.db.consent_grant_epoch(*ev.borrower_key, ev.ts)
            self._grant_epochs.setdefault((ev.tenant_id, ev.event_id), epoch)
        elif (
            t is EventType.CALL_STARTED
            and ev.session_id
            and (d is None or d.decision_type is DecisionType.ALLOW)
        ):
            self.db.open_session(ev.tenant_id, ev.session_id)
        elif (
            t is EventType.CALL_ENDED
            and ev.session_id
            and trusted
            and (d is None or d.state_transition.get("session_status") == "TERMINATED")
        ):
            self.db.terminate_session(ev.tenant_id, ev.session_id, self.clock(ev))
        elif (
            t in (EventType.LEDGER_SNAPSHOT_RECORDED, EventType.PAYMENT_POSTED) and trusted and ev.account_key
        ):
            acc = self.engine.accounts.get(ev.account_key)
            if acc is not None:
                self.db.set_ledger_version(
                    ev.tenant_id, ev.lender_id, ev.account_id or "", acc.latest_version
                )

    # -------------------------------------------------------------------------------------- tools
    def _request(self, ev: Event, now: datetime) -> GatewayResult:
        p = ev.p
        d = self.engine.process(ev)
        res = GatewayResult(d)
        policy = self.store.resolve(ev.tenant_id, ev.lender_id, ev.ts)
        if d is not None and d.decision_type is DecisionType.ALLOW and policy is not None:
            spec, ttl, _grace, _rules = policy.tool_spec(p.tool)
            borrower = self.engine.borrowers[ev.borrower_key]
            grant_refs = [
                borrower.consent_status(scope.value, ev.ts, ev.session_key)[1]
                for scope in (spec.consent_scopes if spec else ())
            ]
            epoch = min(
                (self._grant_epochs.get((ev.tenant_id, refs[0]), -1) if refs else -1 for refs in grant_refs),
                default=None,
            )
            auth_id = f"auth.{p.tool_call_id}"
            if len(auth_id) > 128:
                auth_id = f"auth:{sha256(p.tool_call_id.encode()).hexdigest()}"
            h = args_hash(p.tool, dict(p.args))
            out = self.db.issue_authorization(
                tenant=ev.tenant_id,
                lender=ev.lender_id,
                borrower=ev.borrower_id,
                session_id=ev.session_id,
                authorization_id=auth_id,
                tool_call_id=p.tool_call_id,
                tool=p.tool,
                args_hash=h,
                account_id=ev.account_id,
                issued_at=now,
                expires_at=now + timedelta(seconds=ttl),
                ledger_version=p.ledger_version,
                consent_epoch=epoch,
            )
            res.commit = out
            if out.ok:
                self._record(d)
                res.authorization_id = auth_id
                self._feed(
                    self._gw_event(
                        ev,
                        EventType.TOOL_CALL_AUTHORIZED,
                        {
                            "tool_call_id": p.tool_call_id,
                            "authorization_id": auth_id,
                            "expires_at": (now + timedelta(seconds=ttl)).isoformat(),
                            "ledger_version": p.ledger_version,
                            "args_hash": h,
                        },
                        now,
                    ),
                    res,
                )
                return res
            inv, enforcement = CAS_INVARIANT.get(out.reason, ("INV-19", Enforcement.BLOCK))
            d = self.engine.amend(
                d, [C.kob(inv, V, out.reason, enforcement=enforcement, facts={"commit": out.detail})]
            )
            res.decision = d
        self._record(d)
        reasons = d.reason_codes if d else ["NO_DECISION"]
        self._feed(
            self._gw_event(
                ev,
                EventType.TOOL_CALL_REJECTED,
                {"tool_call_id": p.tool_call_id, "reasons": reasons[:32]},
                now,
            ),
            res,
        )
        return res

    def _execute(self, ev: Event, now: datetime) -> GatewayResult:
        p = ev.p
        snap = self.engine.snapshot(ev)
        d = self.engine.process(ev)
        res = GatewayResult(d)
        if d is None or d.decision_type is not DecisionType.ALLOW or not p.committed:
            self._record(d)
            return res
        s = self.engine.sessions.get(ev.session_key) if ev.session_key else None
        req = s.tool_requests.get(p.tool_call_id) if s else None
        tool = req.tool if req else "unknown"
        policy = self.store.resolve(ev.tenant_id, ev.lender_id, ev.ts)
        spec, _ttl, grace, _r = policy.tool_spec(tool) if policy else (None, 0, 0, ())
        out = self.db.consume(
            tenant=ev.tenant_id,
            authorization_id=p.authorization_id,
            tool_call_id=p.tool_call_id,
            args_hash=p.args_hash or (req.args_hash if req else ""),
            idempotency_key=p.idempotency_key,
            at=now,
            grace_s=grace,
            require_authorization=spec is None or spec.restricted,
        )
        res.commit = out
        if not out.ok:
            res.decision = self._commit_failed(d, snap, out)
        self._record(res.decision)
        return res

    # -------------------------------------------------------------------------------------- contact
    def _budgets(self, ev: Event, channel: str) -> list[tuple[datetime, int | None, int | None]]:
        policy = self.store.resolve(ev.tenant_id, ev.lender_id, ev.ts)
        if policy is None:
            return []
        acc = self.engine.accounts.get(ev.account_key) if ev.account_key else None
        product, overdue = Engine._product_and_overdue(acc)
        out = []
        for r in policy.rules_for(
            Template.CONTACT_BUDGET, product_type=product, channel=channel, overdue=overdue
        ):
            pr = r.params
            local = ev.ts.astimezone(ZoneInfo(pr.timezone))
            if pr.period == "CALENDAR_DAY":
                start = datetime.combine(local.date(), time(0), tzinfo=ZoneInfo(pr.timezone))
            elif pr.period == "ROLLING_24H":
                start = ev.ts - timedelta(hours=24)
            else:
                start = ev.ts - timedelta(days=7)
            out.append((start, pr.per_channel.get(channel), pr.total))  # type: ignore[call-overload]
        return out

    def _contact(self, ev: Event, now: datetime) -> GatewayResult:
        p = ev.p
        snap = self.engine.snapshot(ev)
        d = self.engine.process(ev)
        res = GatewayResult(d)
        if d is not None and d.decision_type is DecisionType.ALLOW:
            out = self.db.reserve_contact(
                tenant=ev.tenant_id,
                lender=ev.lender_id,
                borrower=ev.borrower_id,
                channel=p.channel.value,
                at=now,
                reservation_id=p.reservation_id or ev.event_id,
                budgets=self._budgets(ev, p.channel.value),
                commit=ev.type is EventType.CONTACT_ATTEMPTED,
            )
            res.commit = out
            if not out.ok:
                res.decision = self._commit_failed(d, snap, out)
        self._record(res.decision)
        return res

    # -------------------------------------------------------------------------------------- speech
    def _propose(self, ev: Event, now: datetime) -> GatewayResult:
        p = ev.p
        d = self.engine.process(ev)
        res = GatewayResult(d)
        self._record(d)
        s = self.engine.sessions.get(ev.session_key) if ev.session_key else None
        if d is None or d.decision_type is DecisionType.ALLOW:
            self._feed(
                self._gw_event(
                    ev, EventType.AGENT_RESPONSE_APPROVED, {"generation_id": p.generation_id}, now
                ),
                res,
            )
        elif s is not None:
            s.generations.setdefault(p.generation_id, "REJECTED")
        return res


__all__ = ["CAS_INVARIANT", "Gateway", "GatewayResult", "Severity"]
