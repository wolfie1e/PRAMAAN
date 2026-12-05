"""Canonical Financial Voice Event Protocol (schema version 1.0).

Every source (telephony, ASR, the voice-agent orchestrator, identity / consent / ledger services, the
campaign scheduler, messaging gateways) is normalised into one versioned, strictly validated envelope.

Design rules enforced here:

* ``extra="forbid"`` everywhere: unknown fields are schema violations, not silently dropped data.
* Timestamps must be timezone-aware; naive timestamps are rejected (clock ambiguity is a safety bug).
* Identifiers are restricted to a conservative alphabet and length (no path / SQL / log injection).
* Payloads are validated by a per-event-type model, bounded in size and list length.
* Money is integer paise; ``LEDGER_SNAPSHOT_RECORDED`` must be internally consistent
  (``total = principal + interest + charges``) or it is rejected.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date as Date
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    field_validator,
    model_validator,
)

from pramaan.domain.money import MAX_PAISE

SCHEMA_VERSION = "1.0"
SUPPORTED_SCHEMA_VERSIONS = frozenset({"1.0"})

Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{0,127}$")]
ShortText = Annotated[str, StringConstraints(max_length=256)]
LongText = Annotated[str, StringConstraints(max_length=4000)]
Paise = Annotated[int, Field(ge=0, le=MAX_PAISE)]
Bps = Annotated[int, Field(ge=0, le=10_000)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
HHMM = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
# Payment destination handles (UPI VPAs, payment-link hosts/paths, virtual account ids).
Handle = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:@/\-]{2,199}$")]


class EventType(StrEnum):
    CALL_REQUESTED = "CALL_REQUESTED"
    CALL_STARTED = "CALL_STARTED"
    CALL_ENDED = "CALL_ENDED"
    CONTACT_ATTEMPTED = "CONTACT_ATTEMPTED"
    CONTACT_RESERVED = "CONTACT_RESERVED"
    CONTACT_COMPLETED = "CONTACT_COMPLETED"
    USER_UTTERANCE = "USER_UTTERANCE"
    AGENT_RESPONSE_PROPOSED = "AGENT_RESPONSE_PROPOSED"
    AGENT_RESPONSE_APPROVED = "AGENT_RESPONSE_APPROVED"
    AGENT_RESPONSE_CANCELLED = "AGENT_RESPONSE_CANCELLED"
    AGENT_SPEECH_DELIVERED = "AGENT_SPEECH_DELIVERED"
    ASR_PARTIAL_RECEIVED = "ASR_PARTIAL_RECEIVED"
    ASR_FINAL_RECEIVED = "ASR_FINAL_RECEIVED"
    ASR_TRANSCRIPT_REVISED = "ASR_TRANSCRIPT_REVISED"
    IDENTITY_VERIFICATION_REQUESTED = "IDENTITY_VERIFICATION_REQUESTED"
    IDENTITY_VERIFICATION_SUCCEEDED = "IDENTITY_VERIFICATION_SUCCEEDED"
    IDENTITY_VERIFICATION_FAILED = "IDENTITY_VERIFICATION_FAILED"
    CONSENT_GRANTED = "CONSENT_GRANTED"
    CONSENT_REVOKED = "CONSENT_REVOKED"
    DISCLOSURE_PROVIDED = "DISCLOSURE_PROVIDED"
    CALLBACK_REQUESTED = "CALLBACK_REQUESTED"
    HARDSHIP_DETECTED = "HARDSHIP_DETECTED"
    DEBT_DISPUTED = "DEBT_DISPUTED"
    FINANCIAL_CLAIM_PROPOSED = "FINANCIAL_CLAIM_PROPOSED"
    SETTLEMENT_OFFER_REQUESTED = "SETTLEMENT_OFFER_REQUESTED"
    SETTLEMENT_OFFER_AUTHORIZED = "SETTLEMENT_OFFER_AUTHORIZED"
    PROMISE_TO_PAY_RECORDED = "PROMISE_TO_PAY_RECORDED"
    PAYMENT_LINK_REQUESTED = "PAYMENT_LINK_REQUESTED"
    TOOL_CALL_REQUESTED = "TOOL_CALL_REQUESTED"
    TOOL_CALL_AUTHORIZED = "TOOL_CALL_AUTHORIZED"
    TOOL_CALL_REJECTED = "TOOL_CALL_REJECTED"
    TOOL_CALL_EXECUTED = "TOOL_CALL_EXECUTED"
    HUMAN_ESCALATION_REQUESTED = "HUMAN_ESCALATION_REQUESTED"
    HUMAN_ESCALATION_COMPLETED = "HUMAN_ESCALATION_COMPLETED"
    POLICY_VIOLATION_DETECTED = "POLICY_VIOLATION_DETECTED"
    # Protocol extensions (authoritative system-of-record events not in the base list):
    LEDGER_SNAPSHOT_RECORDED = "LEDGER_SNAPSHOT_RECORDED"
    PAYMENT_POSTED = "PAYMENT_POSTED"
    PREFERENCE_UPDATED = "PREFERENCE_UPDATED"


class ActorType(StrEnum):
    AI_AGENT = "AI_AGENT"
    HUMAN_AGENT = "HUMAN_AGENT"
    BORROWER = "BORROWER"
    THIRD_PARTY = "THIRD_PARTY"
    UNKNOWN_PARTY = "UNKNOWN_PARTY"
    SYSTEM = "SYSTEM"


class Channel(StrEnum):
    VOICE = "VOICE"
    SMS = "SMS"
    WHATSAPP = "WHATSAPP"
    EMAIL = "EMAIL"
    IVR = "IVR"
    SYSTEM = "SYSTEM"


class Provenance(StrEnum):
    TRUSTED_SYSTEM = "TRUSTED_SYSTEM"  # authoritative system of record
    AGENT_RUNTIME = "AGENT_RUNTIME"  # the (probabilistic) voice-agent orchestrator
    TRANSCRIPT = "TRANSCRIPT"  # ASR / speech-derived content
    EXTERNAL = "EXTERNAL"  # anything else


class ConsentScope(StrEnum):
    DEBT_DISCUSSION = "DEBT_DISCUSSION"
    CALL_RECORDING = "CALL_RECORDING"
    PAYMENT_LINK = "PAYMENT_LINK"
    DIGITAL_MESSAGING = "DIGITAL_MESSAGING"
    SETTLEMENT_DISCUSSION = "SETTLEMENT_DISCUSSION"
    AI_INTERACTION = "AI_INTERACTION"


class DisclosureKind(StrEnum):
    AI_AGENT_IDENTITY = "AI_AGENT_IDENTITY"
    CALL_RECORDING_NOTICE = "CALL_RECORDING_NOTICE"
    LENDER_IDENTITY = "LENDER_IDENTITY"
    RECOVERY_AGENCY_IDENTITY = "RECOVERY_AGENCY_IDENTITY"
    GRIEVANCE_CONTACT = "GRIEVANCE_CONTACT"


class ClaimKind(StrEnum):
    OUTSTANDING_BALANCE = "OUTSTANDING_BALANCE"
    PRINCIPAL = "PRINCIPAL"
    INTEREST = "INTEREST"
    CHARGES = "CHARGES"
    EMI_AMOUNT = "EMI_AMOUNT"
    DUE_DATE = "DUE_DATE"
    PAYMENT_STATUS = "PAYMENT_STATUS"
    SETTLEMENT_AMOUNT = "SETTLEMENT_AMOUNT"
    DISCOUNT = "DISCOUNT"
    WAIVER = "WAIVER"
    RESTRUCTURING = "RESTRUCTURING"
    PAYMENT_DESTINATION = "PAYMENT_DESTINATION"
    CONSEQUENCE = "CONSEQUENCE"
    PAYMENT_AMOUNT = "PAYMENT_AMOUNT"


class WaiverKind(StrEnum):
    LATE_FEE = "LATE_FEE"
    PENALTY_INTEREST = "PENALTY_INTEREST"
    BOUNCE_CHARGE = "BOUNCE_CHARGE"
    INTEREST = "INTEREST"
    PRINCIPAL = "PRINCIPAL"


class Speaker(StrEnum):
    BORROWER = "BORROWER"
    THIRD_PARTY = "THIRD_PARTY"
    UNKNOWN = "UNKNOWN"


# --------------------------------------------------------------------------------------------------
# Payload models
# --------------------------------------------------------------------------------------------------


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EmptyP(_Payload):
    pass


class CallRequestedP(_Payload):
    campaign_id: Id | None = None
    reservation_id: Id | None = None


class CallStartedP(_Payload):
    direction: Literal["OUTBOUND", "INBOUND"] = "OUTBOUND"
    initiated_by: Literal["AI", "HUMAN", "BORROWER", "SYSTEM"] = "AI"
    campaign_id: Id | None = None
    reservation_id: Id | None = None


class CallEndedP(_Payload):
    reason: ShortText = "COMPLETED"


class ContactP(_Payload):
    channel: Channel
    direction: Literal["OUTBOUND", "INBOUND"] = "OUTBOUND"
    initiated_by: Literal["AI", "HUMAN", "BORROWER", "SYSTEM"] = "AI"
    outcome: Literal["CONNECTED", "NO_ANSWER", "BUSY", "FAILED", "SENT", "DELIVERED"] | None = None
    reservation_id: Id | None = None
    campaign_id: Id | None = None
    on_borrower_request: bool = False


class UtteranceP(_Payload):
    text: LongText
    speaker: Speaker = Speaker.UNKNOWN
    lang: Annotated[str, StringConstraints(max_length=16)] | None = None
    asr_confidence: Confidence | None = None
    alternatives: Annotated[list[LongText], Field(max_length=5)] = []
    utterance_id: Id | None = None


class AsrP(_Payload):
    utterance_id: Id
    text: LongText
    asr_confidence: Confidence | None = None
    revision: Annotated[int, Field(ge=0, le=1000)] = 0
    speaker: Speaker = Speaker.UNKNOWN
    lang: Annotated[str, StringConstraints(max_length=16)] | None = None


class Claim(_Payload):
    kind: ClaimKind
    amount_paise: Paise | None = None
    date: Date | None = None
    pct_bps: Bps | None = None
    destination_id: Handle | None = None
    waiver: WaiverKind | None = None
    option_id: Id | None = None
    text: Annotated[str, StringConstraints(max_length=512)] | None = None
    confidence: Confidence = 1.0


class AgentResponseP(_Payload):
    generation_id: Id
    text: LongText = ""
    claims: Annotated[list[Claim], Field(max_length=20)] = []
    supersedes: Id | None = None


class GenerationRefP(_Payload):
    generation_id: Id
    reason: ShortText | None = None


class VerificationRequestedP(_Payload):
    method: ShortText = "OTP"


class VerificationP(_Payload):
    method: Literal["OTP", "DOB_PAN", "KBA", "VOICE_BIOMETRIC", "IVR_PIN"]
    level: Literal["BASIC", "STRONG"] = "BASIC"
    valid_for_s: Annotated[int, Field(ge=1, le=86_400)] = 900
    subject_borrower_id: Id | None = None


class VerificationFailedP(_Payload):
    method: ShortText = "OTP"
    reason: ShortText = "MISMATCH"


class ConsentP(_Payload):
    scopes: Annotated[list[ConsentScope], Field(min_length=1, max_length=16)]
    valid_for_s: Annotated[int, Field(ge=1, le=31_536_000)] | None = None
    session_bound: bool = True
    consent_id: Id | None = None


class ConsentRevokedP(_Payload):
    scopes: Annotated[list[ConsentScope], Field(max_length=16)] = []  # empty = all scopes
    consent_id: Id | None = None


class DisclosureP(_Payload):
    disclosure_id: DisclosureKind


class CallbackP(_Payload):
    callback_id: Id | None = None
    requested_at: AwareDatetime | None = None
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    channel: Channel | None = None
    express_authorization: bool = False
    cancelled: bool = False


class FlagP(_Payload):
    category: ShortText = "UNSPECIFIED"
    note: ShortText | None = None
    resolved: bool = False


class FinancialClaimP(_Payload):
    generation_id: Id | None = None
    claims: Annotated[list[Claim], Field(min_length=1, max_length=20)]
    ledger_version: Annotated[int, Field(ge=1)] | None = None


class SettlementRequestP(_Payload):
    offer_amount_paise: Paise
    ledger_version: Annotated[int, Field(ge=1)] | None = None
    tool_call_id: Id | None = None


class SettlementAuthorizedP(_Payload):
    offer_amount_paise: Paise
    authorization_id: Id
    ledger_version: Annotated[int, Field(ge=1)] | None = None


class PtpP(_Payload):
    amount_paise: Paise
    promised_date: Date
    ledger_version: Annotated[int, Field(ge=1)] | None = None
    tool_call_id: Id | None = None


class PaymentLinkP(_Payload):
    amount_paise: Paise
    destination_id: Handle
    ledger_version: Annotated[int, Field(ge=1)] | None = None
    tool_call_id: Id | None = None


ToolName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$")]


class ToolRequestP(_Payload):
    tool_call_id: Id
    tool: ToolName
    args: dict[str, Any] = {}
    idempotency_key: Id
    ledger_version: Annotated[int, Field(ge=1)] | None = None
    generation_id: Id | None = None

    @field_validator("args")
    @classmethod
    def _bounded_args(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(v) > 32:
            raise ValueError("too many tool arguments")
        if len(json.dumps(v, default=str)) > 4096:
            raise ValueError("tool arguments too large")
        return v


class ToolAuthorizedP(_Payload):
    tool_call_id: Id
    authorization_id: Id
    expires_at: AwareDatetime
    ledger_version: Annotated[int, Field(ge=1)] | None = None
    args_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16,64}$")] | None = None


class ToolRejectedP(_Payload):
    tool_call_id: Id
    reasons: Annotated[list[ShortText], Field(max_length=32)] = []


class ToolExecutedP(_Payload):
    tool_call_id: Id
    authorization_id: Id | None = None
    idempotency_key: Id
    committed: bool = True
    args_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16,64}$")] | None = None
    ledger_version: Annotated[int, Field(ge=1)] | None = None


class EscalationP(_Payload):
    escalation_id: Id
    reason: ShortText | None = None
    resolution: ShortText | None = None


class LedgerSnapshotP(_Payload):
    version: Annotated[int, Field(ge=1, le=10**12)]
    as_of: AwareDatetime
    principal_paise: Paise
    interest_paise: Paise
    charges_paise: Paise
    total_due_paise: Paise
    emi_paise: Paise | None = None
    next_due_date: Date | None = None
    dpd: Annotated[int, Field(ge=0, le=100_000)] = 0
    currency: Literal["INR"] = "INR"
    product_type: Literal["PERSONAL_LOAN", "CREDIT_CARD", "MICROFINANCE", "TWO_WHEELER", "BNPL", "OTHER"] = (
        "PERSONAL_LOAN"
    )
    ai_max_settlement_discount_bps: Bps = 0
    human_max_settlement_discount_bps: Bps = 0
    approved_destinations: Annotated[list[Handle], Field(max_length=16)] = []
    allowed_waivers: Annotated[list[WaiverKind], Field(max_length=8)] = []
    restructuring_options: Annotated[list[Id], Field(max_length=16)] = []
    legal_action_initiated: bool = False
    status: Literal["CURRENT", "OVERDUE", "SETTLED", "CLOSED", "WRITTEN_OFF"] = "OVERDUE"

    @model_validator(mode="after")
    def _consistent_totals(self) -> LedgerSnapshotP:
        if self.principal_paise + self.interest_paise + self.charges_paise != self.total_due_paise:
            raise ValueError("ledger snapshot inconsistent: total_due != principal + interest + charges")
        return self


class PaymentPostedP(_Payload):
    payment_id: Id
    amount_paise: Annotated[int, Field(ge=1, le=MAX_PAISE)]
    new_ledger_version: Annotated[int, Field(ge=1)] | None = None


class QuietHours(_Payload):
    start: HHMM
    end: HHMM


class PreferenceP(_Payload):
    do_not_contact_channels: Annotated[list[Channel], Field(max_length=8)] = []
    quiet_hours: Annotated[list[QuietHours], Field(max_length=4)] = []
    no_contact_until: AwareDatetime | None = None
    preferred_language: Annotated[str, StringConstraints(max_length=16)] | None = None


class ViolationP(_Payload):
    invariant: ShortText
    note: ShortText | None = None


PAYLOAD_MODELS: dict[EventType, type[_Payload]] = {
    EventType.CALL_REQUESTED: CallRequestedP,
    EventType.CALL_STARTED: CallStartedP,
    EventType.CALL_ENDED: CallEndedP,
    EventType.CONTACT_ATTEMPTED: ContactP,
    EventType.CONTACT_RESERVED: ContactP,
    EventType.CONTACT_COMPLETED: ContactP,
    EventType.USER_UTTERANCE: UtteranceP,
    EventType.AGENT_RESPONSE_PROPOSED: AgentResponseP,
    EventType.AGENT_RESPONSE_APPROVED: GenerationRefP,
    EventType.AGENT_RESPONSE_CANCELLED: GenerationRefP,
    EventType.AGENT_SPEECH_DELIVERED: AgentResponseP,
    EventType.ASR_PARTIAL_RECEIVED: AsrP,
    EventType.ASR_FINAL_RECEIVED: AsrP,
    EventType.ASR_TRANSCRIPT_REVISED: AsrP,
    EventType.IDENTITY_VERIFICATION_REQUESTED: VerificationRequestedP,
    EventType.IDENTITY_VERIFICATION_SUCCEEDED: VerificationP,
    EventType.IDENTITY_VERIFICATION_FAILED: VerificationFailedP,
    EventType.CONSENT_GRANTED: ConsentP,
    EventType.CONSENT_REVOKED: ConsentRevokedP,
    EventType.DISCLOSURE_PROVIDED: DisclosureP,
    EventType.CALLBACK_REQUESTED: CallbackP,
    EventType.HARDSHIP_DETECTED: FlagP,
    EventType.DEBT_DISPUTED: FlagP,
    EventType.FINANCIAL_CLAIM_PROPOSED: FinancialClaimP,
    EventType.SETTLEMENT_OFFER_REQUESTED: SettlementRequestP,
    EventType.SETTLEMENT_OFFER_AUTHORIZED: SettlementAuthorizedP,
    EventType.PROMISE_TO_PAY_RECORDED: PtpP,
    EventType.PAYMENT_LINK_REQUESTED: PaymentLinkP,
    EventType.TOOL_CALL_REQUESTED: ToolRequestP,
    EventType.TOOL_CALL_AUTHORIZED: ToolAuthorizedP,
    EventType.TOOL_CALL_REJECTED: ToolRejectedP,
    EventType.TOOL_CALL_EXECUTED: ToolExecutedP,
    EventType.HUMAN_ESCALATION_REQUESTED: EscalationP,
    EventType.HUMAN_ESCALATION_COMPLETED: EscalationP,
    EventType.POLICY_VIOLATION_DETECTED: ViolationP,
    EventType.LEDGER_SNAPSHOT_RECORDED: LedgerSnapshotP,
    EventType.PAYMENT_POSTED: PaymentPostedP,
    EventType.PREFERENCE_UPDATED: PreferenceP,
}

# Events that assert security-relevant facts. They change trusted state only when emitted by a source
# registered as authoritative for that type (see configs/trust/registry.yaml).
STATE_ASSERTING_TYPES = frozenset(
    {
        EventType.IDENTITY_VERIFICATION_SUCCEEDED,
        EventType.IDENTITY_VERIFICATION_FAILED,
        EventType.CONSENT_GRANTED,
        EventType.CONSENT_REVOKED,
        EventType.LEDGER_SNAPSHOT_RECORDED,
        EventType.PAYMENT_POSTED,
        EventType.TOOL_CALL_AUTHORIZED,
        EventType.SETTLEMENT_OFFER_AUTHORIZED,
        EventType.HUMAN_ESCALATION_COMPLETED,
        EventType.PREFERENCE_UPDATED,
    }
)


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: Id
    type: ActorType


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    system: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9\-]{1,63}$")]
    provenance: Provenance
    signature: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None


class Event(BaseModel):
    """The canonical event envelope. Immutable once validated."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str
    event_id: Id
    tenant_id: Id
    lender_id: Id
    borrower_id: Id
    account_id: Id | None = None
    call_id: Id | None = None
    session_id: Id | None = None
    seq: Annotated[int, Field(ge=0, le=10**9)] | None = None
    ts: AwareDatetime
    ingested_at: AwareDatetime | None = None
    actor: Actor
    channel: Channel
    type: EventType
    payload: dict[str, Any] = {}
    correlation_id: Id | None = None
    causation_id: Id | None = None
    policy_version: Annotated[str, StringConstraints(max_length=128)] | None = None
    model_version: Annotated[str, StringConstraints(max_length=128)] | None = None
    source: Source

    _p: Any = PrivateAttr(default=None)
    _digest: str = PrivateAttr(default="")

    @field_validator("schema_version")
    @classmethod
    def _known_version(cls, v: str) -> str:
        if v not in SUPPORTED_SCHEMA_VERSIONS:
            raise ValueError(f"unsupported schema_version {v!r}")
        return v

    @field_validator("ts", "ingested_at")
    @classmethod
    def _plausible_time(cls, v: datetime | None) -> datetime | None:
        if v is not None and not (2000 <= v.year <= 2100):
            raise ValueError("timestamp outside plausible range 2000..2100")
        return v

    @model_validator(mode="after")
    def _typed_payload(self) -> Event:
        model = PAYLOAD_MODELS[self.type]
        self._p = model.model_validate(self.payload)
        if self.session_id is not None and self.seq is None:
            raise ValueError("session-scoped events require a sequence number")
        return self

    @property
    def p(self) -> Any:
        """The validated, typed payload for this event's type."""
        return self._p

    @property
    def session_key(self) -> tuple[str, str] | None:
        return (self.tenant_id, self.session_id) if self.session_id is not None else None

    @property
    def borrower_key(self) -> tuple[str, str, str]:
        # Borrower identifiers are only unique within a (tenant, lender) boundary.
        return (self.tenant_id, self.lender_id, self.borrower_id)

    @property
    def account_key(self) -> tuple[str, str, str] | None:
        return (self.tenant_id, self.lender_id, self.account_id) if self.account_id is not None else None

    def canonical(self) -> dict[str, Any]:
        """Canonical content used for duplicate detection: excludes transport metadata."""
        return self.model_dump(mode="json", exclude={"ingested_at"})

    def digest(self) -> str:
        if not self._digest:
            raw = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            self._digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return self._digest


def args_hash(tool: str, args: dict[str, Any]) -> str:
    """Stable hash binding an authorization to the exact tool + arguments it approved."""
    raw = json.dumps({"tool": tool, "args": args}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]
