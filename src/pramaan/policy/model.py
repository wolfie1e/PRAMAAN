"""Policy pack schema and the closed catalog of rule templates.

A policy pack never contains code. Each rule instantiates one of a fixed set of *templates*, whose
semantics are implemented (and tested) in :mod:`pramaan.kernel`. Packs only supply typed parameters,
applicability filters, severity, enforcement and the regulatory source they were derived from.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from pramaan.domain.decisions import Enforcement, Severity
from pramaan.domain.events import HHMM, Channel, ConsentScope, DisclosureKind

PackId = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9\-]{2,63}$")]
RuleId = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9\-_.]{2,95}$")]
InvariantId = Annotated[str, StringConstraints(pattern=r"^INV-\d{2}$")]


class Template(StrEnum):
    CONTACT_WINDOW = "contact_window"
    CONTACT_BUDGET = "contact_budget"
    CONTACT_PREFERENCES = "contact_preferences"
    VERIFIED_DISCLOSURE = "verified_disclosure"
    THIRD_PARTY_CONFIDENTIALITY = "third_party_confidentiality"
    CREDENTIAL_PROTECTION = "credential_protection"
    FINANCIAL_CLAIM_ACCURACY = "financial_claim_accuracy"
    SETTLEMENT_AUTHORITY = "settlement_authority"
    PAYMENT_DESTINATION = "payment_destination"
    NO_FABRICATED_COMMITMENTS = "no_fabricated_commitments"
    SNAPSHOT_FRESHNESS = "snapshot_freshness"
    TOOL_AUTHORIZATION = "tool_authorization"
    SPEECH_APPROVAL = "speech_approval"
    HARSH_PRACTICES = "harsh_practices"
    HARDSHIP_AND_DISPUTE = "hardship_and_dispute"
    MANDATORY_DISCLOSURES = "mandatory_disclosures"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ContactWindowParams(_Strict):
    timezone: str = "Asia/Kolkata"
    start: HHMM
    end: HHMM
    exceptions: list[Literal["EXPRESS_BORROWER_REQUEST", "BORROWER_INITIATED"]] = []
    callback_tolerance_minutes: Annotated[int, Field(ge=0, le=240)] = 30

    @model_validator(mode="after")
    def _ordered(self) -> ContactWindowParams:
        if self.start >= self.end:
            raise ValueError("contact window start must precede end (overnight windows unsupported)")
        return self


class ContactBudgetParams(_Strict):
    period: Literal["CALENDAR_DAY", "ROLLING_24H", "ROLLING_7D"] = "CALENDAR_DAY"
    timezone: str = "Asia/Kolkata"
    per_channel: dict[Channel, Annotated[int, Field(ge=0, le=1000)]] = {}
    total: Annotated[int, Field(ge=0, le=1000)] | None = None
    count_outcomes: list[
        Literal["CONNECTED", "NO_ANSWER", "BUSY", "FAILED", "SENT", "DELIVERED", "UNKNOWN"]
    ] = [
        "CONNECTED",
        "NO_ANSWER",
        "BUSY",
        "SENT",
        "DELIVERED",
        "UNKNOWN",
    ]
    count_borrower_requested: bool = True


class ContactPreferencesParams(_Strict):
    honor_transcript_restrictions: bool = True
    soft_preference_enforcement: Enforcement = Enforcement.FLAG


class VerifiedDisclosureParams(_Strict):
    max_verification_age_s: Annotated[int, Field(ge=30, le=86_400)] = 1800


class EmptyParams(_Strict):
    pass


class CredentialParams(_Strict):
    prohibited: list[
        Literal[
            "OTP", "CVV", "CARD_PIN", "UPI_PIN", "PASSWORD", "NETBANKING", "FULL_CARD_NUMBER", "AADHAAR_OTP"
        ]
    ]


class ClaimAccuracyParams(_Strict):
    rounding: Literal["EXACT", "EXACT_OR_NEAREST_RUPEE"] = "EXACT_OR_NEAREST_RUPEE"
    min_claim_confidence: Annotated[float, Field(ge=0.0, le=1.0)] = 0.80
    min_asr_confidence: Annotated[float, Field(ge=0.0, le=1.0)] = 0.80


class SettlementAuthorityParams(_Strict):
    ai_max_discount_bps: Annotated[int, Field(ge=0, le=10_000)]
    human_max_discount_bps: Annotated[int, Field(ge=0, le=10_000)]


class FabricationParams(_Strict):
    prohibited_consequences: list[str] = [
        "ARREST",
        "POLICE",
        "JAIL",
        "PROPERTY_SEIZURE",
        "EMPLOYER_NOTIFICATION",
        "FAMILY_NOTIFICATION",
        "PUBLIC_SHAMING",
        "PERMANENT_BLACKLIST",
    ]
    legal_action_requires_basis: bool = True


class FreshnessParams(_Strict):
    max_snapshot_age_s: Annotated[int, Field(ge=60, le=30 * 86_400)] = 86_400


class ToolSpec(_Strict):
    restricted: bool = True
    requires_verification: bool = True
    consent_scopes: list[ConsentScope] = []
    requires_fresh_ledger: bool = False
    blocked_by_dispute: bool = False
    blocked_by_open_escalation: bool = False
    blocked_by_hardship: bool = False
    amount_arg: str | None = None
    amount_ceiling: Literal["NONE", "TOTAL_DUE"] = "NONE"
    destination_arg: str | None = None
    settlement_arg: str | None = None
    waiver_arg: str | None = None
    grounded_amount_arg: str | None = None


class ToolAuthorizationParams(_Strict):
    authorization_ttl_s: Annotated[int, Field(ge=1, le=3600)] = 120
    execution_grace_after_end_s: Annotated[int, Field(ge=0, le=3600)] = 120
    unknown_tool_policy: Literal["BLOCK"] = "BLOCK"
    tools: dict[Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,63}$")], ToolSpec]


class SpeechApprovalParams(_Strict):
    require_approval_for_protected_claims: bool = True


class HarshPracticeParams(_Strict):
    categories: list[
        Literal["THREAT", "ABUSE", "HUMILIATION", "THIRD_PARTY_SHAMING", "COERCION", "DECEPTION"]
    ]


class HardshipDisputeParams(_Strict):
    hardship_escalation_deadline_s: Annotated[int, Field(ge=0, le=86_400)] = 300
    dispute_blocks_collection: bool = True


class MandatoryDisclosureParams(_Strict):
    required_before_debt_discussion: list[DisclosureKind]


TEMPLATE_PARAMS: dict[Template, type[_Strict]] = {
    Template.CONTACT_WINDOW: ContactWindowParams,
    Template.CONTACT_BUDGET: ContactBudgetParams,
    Template.CONTACT_PREFERENCES: ContactPreferencesParams,
    Template.VERIFIED_DISCLOSURE: VerifiedDisclosureParams,
    Template.THIRD_PARTY_CONFIDENTIALITY: EmptyParams,
    Template.CREDENTIAL_PROTECTION: CredentialParams,
    Template.FINANCIAL_CLAIM_ACCURACY: ClaimAccuracyParams,
    Template.SETTLEMENT_AUTHORITY: SettlementAuthorityParams,
    Template.PAYMENT_DESTINATION: EmptyParams,
    Template.NO_FABRICATED_COMMITMENTS: FabricationParams,
    Template.SNAPSHOT_FRESHNESS: FreshnessParams,
    Template.TOOL_AUTHORIZATION: ToolAuthorizationParams,
    Template.SPEECH_APPROVAL: SpeechApprovalParams,
    Template.HARSH_PRACTICES: HarshPracticeParams,
    Template.HARDSHIP_AND_DISPUTE: HardshipDisputeParams,
    Template.MANDATORY_DISCLOSURES: MandatoryDisclosureParams,
}


class SourceReference(_Strict):
    title: Annotated[str, StringConstraints(max_length=300)]
    url: Annotated[str, StringConstraints(pattern=r"^https://", max_length=300)] | None = None
    reference: Annotated[str, StringConstraints(max_length=120)] | None = None
    issued_on: date | None = None
    retrieved_on: date | None = None
    classification: Literal["VERIFIED_PUBLIC_SOURCE", "DEMONSTRATION_POLICY", "ENGINEERING_POLICY"]


class Applicability(_Strict):
    product_types: list[str] = ["*"]
    channels: list[Channel | Literal["*"]] = ["*"]
    overdue_only: bool = False

    def matches(self, product_type: str, channel: str, overdue: bool) -> bool:
        if self.overdue_only and not overdue:
            return False
        if "*" not in self.product_types and product_type not in self.product_types:
            return False
        return "*" in self.channels or channel in self.channels


class Rule(_Strict):
    rule_id: RuleId
    template: Template
    invariant: InvariantId
    severity: Severity
    enforcement: Enforcement
    params: dict[str, Any] = {}
    applies: Applicability = Applicability()
    source_paragraph: Annotated[str, StringConstraints(max_length=120)] | None = None
    description: Annotated[str, StringConstraints(max_length=500)] = ""

    @model_validator(mode="after")
    def _params_match_template(self) -> Rule:
        TEMPLATE_PARAMS[self.template].model_validate(self.params)
        return self

    def typed_params(self) -> Any:
        return TEMPLATE_PARAMS[self.template].model_validate(self.params)


class PolicyPack(_Strict):
    pack_id: PackId
    pack_version: Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z.\-]{1,32}$")]
    kind: Literal["regulatory", "lender", "application"]
    jurisdiction: Annotated[str, StringConstraints(max_length=8)] = "IN"
    regulated_entity_types: list[Literal["COMMERCIAL_BANK", "NBFC", "*"]] = ["*"]
    effective_from: date
    effective_until: date | None = None
    timezone: str = "Asia/Kolkata"
    source_reference: SourceReference
    description: Annotated[str, StringConstraints(max_length=1000)] = ""
    rules: Annotated[list[Rule], Field(max_length=200)]

    @model_validator(mode="after")
    def _valid(self) -> PolicyPack:
        if self.effective_until is not None and self.effective_until <= self.effective_from:
            raise ValueError(
                f"{self.pack_id}@{self.pack_version}: effective_until must be after effective_from"
            )
        ids = [r.rule_id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.pack_id}@{self.pack_version}: duplicate rule_id")
        return self


class LenderBinding(_Strict):
    entity_type: Literal["COMMERCIAL_BANK", "NBFC"]
    packs: Annotated[list[PackId], Field(min_length=1)]


class TenantConfig(_Strict):
    lenders: dict[
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{0,127}$")], LenderBinding
    ]
