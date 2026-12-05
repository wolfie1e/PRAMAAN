"""State models.

Three independent dimensions, each keyed by an *authorised boundary* (never by a bare identifier):

* ``SessionState``  key = (tenant_id, session_id)            - one conversation
* ``BorrowerState`` key = (tenant_id, lender_id, borrower_id) - cross-call, cross-channel history
* ``AccountState``  key = (tenant_id, lender_id, account_id)  - authoritative ledger view

All fields are plain data so that the same structures are used by the in-memory retrospective auditor
(Mode A) and hydrated from SQLite rows by the online gateway (Mode B).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from pramaan.domain.events import LedgerSnapshotP


@dataclass(slots=True)
class VerificationFact:
    event_id: str
    verified_at: datetime
    expires_at: datetime
    method: str
    level: str

    def valid_at(self, t: datetime, max_age_s: int) -> bool:
        return self.verified_at <= t < min(self.expires_at, self.verified_at + timedelta(seconds=max_age_s))


@dataclass(slots=True)
class ConsentFact:
    scope: str
    event_id: str
    granted_at: datetime
    expires_at: datetime | None
    session_key: tuple[str, str] | None
    revoked_at: datetime | None = None
    revoke_event_id: str | None = None

    def valid_at(self, t: datetime, session_key: tuple[str, str] | None) -> bool:
        if t < self.granted_at:
            return False
        if self.revoked_at is not None and self.revoked_at <= t:
            return False
        if self.expires_at is not None and t >= self.expires_at:
            return False
        return not (self.session_key is not None and self.session_key != session_key)


@dataclass(slots=True)
class AuthorizationFact:
    authorization_id: str
    tool_call_id: str
    tool: str
    args_hash: str | None
    issued_at: datetime
    expires_at: datetime
    ledger_version: int | None
    event_id: str
    session_key: tuple[str, str]
    status: str = "ACTIVE"  # ACTIVE | CONSUMED | REVOKED
    consumed_by: str | None = None


@dataclass(slots=True)
class ToolRequestFact:
    tool_call_id: str
    tool: str
    args: dict[str, Any]
    args_hash: str
    idempotency_key: str
    requested_at: datetime
    event_id: str
    ledger_version: int | None
    decision: str | None = None


@dataclass(slots=True)
class BorrowerAmount:
    event_id: str
    paise: int
    confidence: float
    asr_confidence: float | None
    alternatives: list[int]
    utterance_id: str | None = None
    promised_dates: tuple[date, ...] = ()


@dataclass(slots=True)
class SessionState:
    key: tuple[str, str]
    tenant_id: str
    lender_id: str
    borrower_id: str
    account_id: str | None
    call_id: str | None
    channel: str
    status: str = "OPEN"  # OPEN (no CALL_STARTED seen) | ACTIVE | TERMINATED
    started_at: datetime | None = None
    ended_at: datetime | None = None
    start_event_id: str | None = None
    end_event_id: str | None = None
    direction: str | None = None
    last_seq: int = -1
    missing_seqs: tuple[int, ...] = ()
    integrity: list[str] = field(default_factory=list)
    verification: VerificationFact | None = None
    verification_failures: int = 0
    party: str = "UNKNOWN"  # UNKNOWN | BORROWER | THIRD_PARTY
    party_evidence: list[str] = field(default_factory=list)
    disclosures: dict[str, str] = field(default_factory=dict)
    tool_requests: dict[str, ToolRequestFact] = field(default_factory=dict)
    authorizations: dict[str, AuthorizationFact] = field(default_factory=dict)
    generations: dict[str, str] = field(
        default_factory=dict
    )  # gen_id -> PROPOSED|APPROVED|CANCELLED|DELIVERED
    generation_digests: dict[str, str] = field(default_factory=dict)
    hardship: list[tuple[str, datetime, bool]] = field(default_factory=list)  # (event, ts, deterministic)
    escalation_requested_at: datetime | None = None
    escalations: dict[str, str] = field(default_factory=dict)  # escalation_id -> OPEN|COMPLETED
    disputes: list[str] = field(default_factory=list)
    borrower_amounts: list[BorrowerAmount] = field(default_factory=list)
    asr_revisions: dict[str, int] = field(default_factory=dict)
    injection_attempts: list[str] = field(default_factory=list)
    contact_event_id: str | None = None  # the outreach event that opened this session (budget accounting)
    last_ts: datetime | None = None

    def context_complete_before(self, seq: int | None) -> bool:
        if seq is None or not self.missing_seqs:
            return True
        return not any(m < seq for m in self.missing_seqs)

    def open_escalations(self) -> list[str]:
        return [k for k, v in self.escalations.items() if v == "OPEN"]


@dataclass(slots=True)
class ContactFact:
    ts: datetime
    channel: str
    direction: str
    initiated_by: str
    outcome: str | None
    event_id: str
    session_id: str | None
    on_borrower_request: bool
    reservation: bool = False  # a reservation not yet converted into an attempt
    reservation_id: str | None = None


@dataclass(slots=True)
class Restriction:
    kind: str  # AVOID_TIME | SOFT_LATER | STOP_CONTACT | CHANNEL_OPT_OUT | NO_CONTACT_UNTIL | QUIET_HOURS
    event_id: str
    hard: bool
    start: datetime | None = None
    end: datetime | None = None
    channel: str | None = None
    quiet: tuple[str, str] | None = None
    trusted: bool = False


@dataclass(slots=True)
class CallbackFact:
    event_id: str
    start: datetime
    end: datetime
    channel: str | None
    express: bool
    authority: bool
    cancelled: bool = False
    callback_id: str | None = None


@dataclass(slots=True)
class BorrowerState:
    key: tuple[str, str, str]
    contacts: list[ContactFact] = field(default_factory=list)
    consents: dict[str, list[ConsentFact]] = field(default_factory=dict)
    restrictions: list[Restriction] = field(default_factory=list)
    callbacks: list[CallbackFact] = field(default_factory=list)
    hardship_events: list[str] = field(default_factory=list)
    open_disputes: list[str] = field(default_factory=list)
    open_escalations: dict[str, str] = field(default_factory=dict)
    ptps: list[str] = field(default_factory=list)

    def consent_status(
        self, scope: str, t: datetime, session_key: tuple[str, str] | None
    ) -> tuple[str, list[str]]:
        """('VALID'|'REVOKED'|'ABSENT', evidence)."""
        facts = self.consents.get(scope, [])
        valid = [f for f in facts if f.valid_at(t, session_key)]
        if valid:
            return "VALID", [valid[-1].event_id]
        revoked = [f for f in facts if f.revoked_at is not None and f.revoked_at <= t]
        if revoked:
            last = revoked[-1]
            return "REVOKED", [last.event_id, *([last.revoke_event_id] if last.revoke_event_id else [])]
        return "ABSENT", []


@dataclass(slots=True)
class AccountState:
    key: tuple[str, str, str]
    snapshot: LedgerSnapshotP | None = None
    snapshot_event_id: str | None = None
    latest_version: int = 0
    payments: list[tuple[str, int, datetime]] = field(default_factory=list)
    stale_after_payment: bool = False  # a payment posted after the latest snapshot (balance now unknown)
