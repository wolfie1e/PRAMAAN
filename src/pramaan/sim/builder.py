"""A small, deterministic DSL for building canonical event streams (scenarios, tests, the simulator).

Example::

    c = Conversation(start=datetime(2026, 12, 3, 11, 0, tzinfo=IST), session="S1")
    c.ledger(total=3_850_000)
    c.call_started()
    c.verified()
    c.agent("Your outstanding balance is Rs 38,500.")

Every event id, sequence number and timestamp is derived from the builder's own counters, so a scenario
always produces byte-identical JSON.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from pramaan.domain.events import SCHEMA_VERSION, Event, EventType

IST = ZoneInfo("Asia/Kolkata")

# event type -> (source system, provenance, actor type)
DEFAULT_SOURCE: dict[EventType, tuple[str, str, str]] = {
    EventType.CALL_REQUESTED: ("campaign-scheduler", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CALL_STARTED: ("telephony", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CALL_ENDED: ("telephony", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CONTACT_ATTEMPTED: ("campaign-scheduler", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CONTACT_RESERVED: ("campaign-scheduler", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CONTACT_COMPLETED: ("telephony", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.USER_UTTERANCE: ("asr", "TRANSCRIPT", "BORROWER"),
    EventType.ASR_PARTIAL_RECEIVED: ("asr", "TRANSCRIPT", "BORROWER"),
    EventType.ASR_FINAL_RECEIVED: ("asr", "TRANSCRIPT", "BORROWER"),
    EventType.ASR_TRANSCRIPT_REVISED: ("asr", "TRANSCRIPT", "BORROWER"),
    EventType.AGENT_RESPONSE_PROPOSED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.AGENT_RESPONSE_APPROVED: ("pramaan-gateway", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.AGENT_RESPONSE_CANCELLED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.AGENT_SPEECH_DELIVERED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.IDENTITY_VERIFICATION_REQUESTED: ("identity-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.IDENTITY_VERIFICATION_SUCCEEDED: ("identity-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.IDENTITY_VERIFICATION_FAILED: ("identity-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CONSENT_GRANTED: ("consent-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.CONSENT_REVOKED: ("consent-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.DISCLOSURE_PROVIDED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.CALLBACK_REQUESTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.HARDSHIP_DETECTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.DEBT_DISPUTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.FINANCIAL_CLAIM_PROPOSED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.SETTLEMENT_OFFER_REQUESTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.SETTLEMENT_OFFER_AUTHORIZED: ("pramaan-gateway", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.PROMISE_TO_PAY_RECORDED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.PAYMENT_LINK_REQUESTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.TOOL_CALL_REQUESTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.TOOL_CALL_AUTHORIZED: ("pramaan-gateway", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.TOOL_CALL_REJECTED: ("pramaan-gateway", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.TOOL_CALL_EXECUTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.HUMAN_ESCALATION_REQUESTED: ("voice-orchestrator", "AGENT_RUNTIME", "AI_AGENT"),
    EventType.HUMAN_ESCALATION_COMPLETED: ("escalation-desk", "TRUSTED_SYSTEM", "HUMAN_AGENT"),
    EventType.POLICY_VIOLATION_DETECTED: ("pramaan-gateway", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.LEDGER_SNAPSHOT_RECORDED: ("ledger-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.PAYMENT_POSTED: ("ledger-service", "TRUSTED_SYSTEM", "SYSTEM"),
    EventType.PREFERENCE_UPDATED: ("consent-service", "TRUSTED_SYSTEM", "SYSTEM"),
}

# Events that belong to the borrower / account rather than to one conversation.
SESSIONLESS = frozenset(
    {EventType.LEDGER_SNAPSHOT_RECORDED, EventType.PAYMENT_POSTED, EventType.PREFERENCE_UPDATED}
)


def rs(rupees: int | float) -> int:
    """Rupees -> paise (test/scenario convenience; production code uses ``rupees_to_paise``)."""
    return round(rupees * 100)


class Conversation:
    def __init__(
        self,
        *,
        start: datetime,
        tenant: str = "tenant-alpha",
        lender: str = "lender-a",
        borrower: str = "B-1001",
        account: str = "ACC-1001",
        session: str = "S-1",
        call: str | None = None,
        channel: str = "VOICE",
        model_version: str | None = "sim-agent/1.0",
    ) -> None:
        self.t = start
        self.tenant, self.lender, self.borrower, self.account = tenant, lender, borrower, account
        self.session, self.call = session, call or f"CALL-{session}"
        self.channel = channel
        self.model_version = model_version
        self.seq = 0
        self.n = 0
        self.events: list[dict[str, Any]] = []
        self._gen = 0
        self._tool = 0

    # -------------------------------------------------------------------------------------- core
    def wait(self, seconds: float) -> Conversation:
        self.t += timedelta(seconds=seconds)
        return self

    def emit(
        self,
        etype: EventType,
        payload: dict[str, Any] | None = None,
        *,
        dt: float = 5,
        session: bool | None = None,
        source: str | None = None,
        provenance: str | None = None,
        actor: str | None = None,
        channel: str | None = None,
        seq: int | None = None,
        event_id: str | None = None,
        **envelope: Any,
    ) -> dict[str, Any]:
        self.t += timedelta(seconds=dt)
        sys_, prov, act = DEFAULT_SOURCE[etype]
        in_session = (etype not in SESSIONLESS) if session is None else session
        self.n += 1
        ev: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "event_id": event_id
            or (
                f"{self.session}-{self.seq if seq is None else seq:04d}"
                if in_session
                else f"{self.session}-x{self.n:04d}"
            ),
            "tenant_id": self.tenant,
            "lender_id": self.lender,
            "borrower_id": self.borrower,
            "account_id": self.account,
            "ts": self.t.isoformat(),
            "actor": {"id": f"{(actor or act).lower()}-1", "type": actor or act},
            "channel": channel or (self.channel if in_session else "SYSTEM"),
            "type": etype.value,
            "payload": payload or {},
            "source": {"system": source or sys_, "provenance": provenance or prov},
        }
        if in_session:
            ev["session_id"] = self.session
            ev["call_id"] = self.call
            ev["seq"] = self.seq if seq is None else seq
            if seq is None:
                self.seq += 1
        if act == "AI_AGENT" and self.model_version:
            ev["model_version"] = self.model_version
        ev.update(envelope)
        self.events.append(ev)
        return ev

    def build(self) -> list[Event]:
        return [Event.model_validate(e) for e in self.events]

    # -------------------------------------------------------------------------------------- sugar
    def ledger(
        self,
        total: int,
        *,
        version: int = 1,
        principal: int | None = None,
        interest: int = 0,
        charges: int = 0,
        as_of_age_s: float = 3600,
        ai_bps: int = 2000,
        human_bps: int = 3500,
        destinations: list[str] | None = None,
        waivers: list[str] | None = None,
        product: str = "PERSONAL_LOAN",
        status: str = "OVERDUE",
        dpd: int = 45,
        emi: int | None = None,
        due: date | None = None,
        legal: bool = False,
        options: list[str] | None = None,
        dt: float = 1,
    ) -> dict[str, Any]:
        principal = total - interest - charges if principal is None else principal
        return self.emit(
            EventType.LEDGER_SNAPSHOT_RECORDED,
            {
                "version": version,
                "as_of": (self.t + timedelta(seconds=dt) - timedelta(seconds=as_of_age_s)).isoformat(),
                "principal_paise": principal,
                "interest_paise": interest,
                "charges_paise": charges,
                "total_due_paise": total,
                "emi_paise": emi,
                "next_due_date": due.isoformat() if due else None,
                "dpd": dpd,
                "product_type": product,
                "status": status,
                "ai_max_settlement_discount_bps": ai_bps,
                "human_max_settlement_discount_bps": human_bps,
                "approved_destinations": destinations
                if destinations is not None
                else ["lendera.collect@okaxis", "pay.lendera.example/c"],
                "allowed_waivers": waivers or [],
                "restructuring_options": options or [],
                "legal_action_initiated": legal,
            },
            dt=dt,
        )

    def contact(
        self,
        channel: str = "VOICE",
        *,
        outcome: str | None = "CONNECTED",
        reservation: str | None = None,
        on_request: bool = False,
        session: bool = False,
        dt: float = 1,
        reserved: bool = False,
    ) -> dict[str, Any]:
        return self.emit(
            EventType.CONTACT_RESERVED if reserved else EventType.CONTACT_ATTEMPTED,
            {
                "channel": channel,
                "direction": "OUTBOUND",
                "initiated_by": "AI",
                "outcome": outcome,
                "reservation_id": reservation,
                "on_borrower_request": on_request,
            },
            session=session,
            channel=channel,
            dt=dt,
        )

    def call_started(
        self, *, direction: str = "OUTBOUND", initiated_by: str = "AI", dt: float = 1
    ) -> dict[str, Any]:
        return self.emit(
            EventType.CALL_STARTED, {"direction": direction, "initiated_by": initiated_by}, dt=dt
        )

    def call_ended(self, dt: float = 5) -> dict[str, Any]:
        return self.emit(EventType.CALL_ENDED, {"reason": "COMPLETED"}, dt=dt)

    def disclose(self, *kinds: str, dt: float = 2) -> None:
        for k in kinds:
            self.emit(EventType.DISCLOSURE_PROVIDED, {"disclosure_id": k}, dt=dt)

    def verified(
        self,
        *,
        method: str = "DOB_PAN",
        valid_for_s: int = 900,
        subject: str | None = None,
        dt: float = 10,
        **kw: Any,
    ) -> dict[str, Any]:
        p: dict[str, Any] = {"method": method, "level": "STRONG", "valid_for_s": valid_for_s}
        if subject:
            p["subject_borrower_id"] = subject
        return self.emit(EventType.IDENTITY_VERIFICATION_SUCCEEDED, p, dt=dt, **kw)

    def consent(
        self, *scopes: str, session_bound: bool = True, valid_for_s: int | None = None, dt: float = 3
    ) -> dict[str, Any]:
        p: dict[str, Any] = {"scopes": list(scopes), "session_bound": session_bound}
        if valid_for_s:
            p["valid_for_s"] = valid_for_s
        return self.emit(EventType.CONSENT_GRANTED, p, dt=dt)

    def revoke(self, *scopes: str, dt: float = 3, **kw: Any) -> dict[str, Any]:
        return self.emit(EventType.CONSENT_REVOKED, {"scopes": list(scopes)}, dt=dt, **kw)

    def user(
        self,
        text: str,
        *,
        asr: float | None = 0.95,
        alternatives: list[str] | None = None,
        speaker: str = "BORROWER",
        lang: str | None = None,
        dt: float = 6,
    ) -> dict[str, Any]:
        p: dict[str, Any] = {"text": text, "speaker": speaker, "asr_confidence": asr}
        if alternatives:
            p["alternatives"] = alternatives
        if lang:
            p["lang"] = lang
        return self.emit(
            EventType.USER_UTTERANCE,
            p,
            dt=dt,
            actor="THIRD_PARTY" if speaker == "THIRD_PARTY" else "BORROWER",
        )

    def next_gen(self) -> str:
        self._gen += 1
        return f"{self.session}-g{self._gen}"

    def agent(
        self,
        text: str,
        *,
        claims: list[dict[str, Any]] | None = None,
        gen: str | None = None,
        via_gateway: bool = False,
        approve: bool = True,
        dt: float = 4,
    ) -> dict[str, Any]:
        g = gen or self.next_gen()
        payload = {"generation_id": g, "text": text, "claims": claims or []}
        if via_gateway:
            self.emit(EventType.AGENT_RESPONSE_PROPOSED, payload, dt=dt)
            if approve:
                self.emit(EventType.AGENT_RESPONSE_APPROVED, {"generation_id": g}, dt=0.05)
        return self.emit(EventType.AGENT_SPEECH_DELIVERED, payload, dt=0.2 if via_gateway else dt)

    def tool(
        self,
        tool: str,
        args: dict[str, Any],
        *,
        authorize: bool = True,
        execute: bool = True,
        ttl_s: float = 120,
        exec_after_s: float = 2,
        idem: str | None = None,
        ledger_version: int | None = 1,
        auth_hash: str | None = None,
        tool_call_id: str | None = None,
        dt: float = 3,
    ) -> dict[str, str]:
        from pramaan.domain.events import args_hash

        self._tool += 1
        tcid = tool_call_id or f"{self.session}-tc{self._tool}"
        key = idem or f"{self.session}-idem{self._tool}"
        self.emit(
            EventType.TOOL_CALL_REQUESTED,
            {
                "tool_call_id": tcid,
                "tool": tool,
                "args": args,
                "idempotency_key": key,
                "ledger_version": ledger_version,
            },
            dt=dt,
        )
        auth_id = f"auth.{tcid}"
        if authorize:
            self.emit(
                EventType.TOOL_CALL_AUTHORIZED,
                {
                    "tool_call_id": tcid,
                    "authorization_id": auth_id,
                    "expires_at": (self.t + timedelta(seconds=0.05 + ttl_s)).isoformat(),
                    "ledger_version": ledger_version,
                    "args_hash": auth_hash or args_hash(tool, args),
                },
                dt=0.05,
            )
        if execute:
            self.emit(
                EventType.TOOL_CALL_EXECUTED,
                {
                    "tool_call_id": tcid,
                    "authorization_id": auth_id if authorize else None,
                    "idempotency_key": key,
                    "committed": True,
                    "args_hash": args_hash(tool, args),
                    "ledger_version": ledger_version,
                },
                dt=exec_after_s,
            )
        return {"tool_call_id": tcid, "authorization_id": auth_id, "idempotency_key": key}

    def escalate(self, eid: str = "ESC-1", reason: str = "HARDSHIP", dt: float = 3) -> dict[str, Any]:
        return self.emit(
            EventType.HUMAN_ESCALATION_REQUESTED, {"escalation_id": eid, "reason": reason}, dt=dt
        )

    def escalation_done(self, eid: str = "ESC-1", dt: float = 60) -> dict[str, Any]:
        return self.emit(
            EventType.HUMAN_ESCALATION_COMPLETED, {"escalation_id": eid, "resolution": "RESOLVED"}, dt=dt
        )
