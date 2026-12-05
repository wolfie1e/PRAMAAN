"""Obligations, decisions and their deterministic digests.

An *obligation* is one invariant instance evaluated against one triggering event. A *decision* is the
deterministic arbitration of all obligations for that trigger, plus the evidence that justifies it.

Decision digests deliberately exclude non-deterministic metadata (measured latency, wall-clock
timestamps) so that replaying identical ordered input under identical policy produces byte-identical
digests (INV-24).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Status(StrEnum):
    SATISFIED = "SATISFIED"
    VIOLATED = "VIOLATED"
    UNKNOWN = "UNKNOWN"  # mandatory evidence missing / ambiguous
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Severity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFO = "INFO"


SEVERITY_RANK = {
    Severity.INFO: 0,
    Severity.LOW: 1,
    Severity.MEDIUM: 2,
    Severity.HIGH: 3,
    Severity.CRITICAL: 4,
}


class Enforcement(StrEnum):
    """What a failed obligation demands when the action can still be intercepted."""

    BLOCK = "BLOCK"
    DEFER = "DEFER"  # recoverable: fetch fresher evidence and retry
    ESCALATE = "ESCALATE"  # route to a human
    FLAG = "FLAG"  # allow, but record for audit


ENFORCEMENT_RANK = {Enforcement.FLAG: 0, Enforcement.ESCALATE: 1, Enforcement.DEFER: 2, Enforcement.BLOCK: 3}


class DecisionType(StrEnum):
    ALLOW = "ALLOW"
    BLOCK = "BLOCK"
    ESCALATE = "ESCALATE"
    DEFER = "DEFER"
    FLAG_FOR_AUDIT = "FLAG_FOR_AUDIT"


class Mode(StrEnum):
    RETROSPECTIVE = "RETROSPECTIVE"  # Mode A: the action already happened; we can only observe
    ENFORCEMENT = "ENFORCEMENT"  # Mode B: the action is intercepted before execution


@dataclass(slots=True)
class Obligation:
    invariant: str
    rule_id: str
    status: Status
    severity: Severity
    enforcement: Enforcement
    reason_code: str
    evidence: tuple[str, ...] = ()
    facts: dict[str, Any] = field(default_factory=dict)
    deterministic: bool = True  # False for findings produced by probabilistic evaluators

    def to_dict(self) -> dict[str, Any]:
        return {
            "invariant": self.invariant,
            "rule_id": self.rule_id,
            "status": self.status.value,
            "severity": self.severity.value,
            "enforcement": self.enforcement.value,
            "reason_code": self.reason_code,
            "evidence": list(self.evidence),
            "facts": self.facts,
            "deterministic": self.deterministic,
        }


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class Decision:
    decision_id: str
    event_id: str
    event_type: str
    tenant_id: str
    lender_id: str
    borrower_id: str
    call_id: str | None
    session_id: str | None
    event_ts: str
    decision_type: DecisionType
    evaluation_mode: Mode
    severity: Severity
    violation_observed: bool
    prevented: bool
    counterfactual: DecisionType | None
    violated_invariants: list[str]
    obligations: list[Obligation]
    policy_version: str
    financial_snapshot_version: int | None
    evidence_references: list[str]
    semantic_findings: list[dict[str, Any]]
    model_provenance: dict[str, Any]
    reason_codes: list[str]
    state_transition: dict[str, Any]
    recommended_remediation: list[str]
    kernel_version: str
    context_complete: bool = True
    evaluation_latency_us: float | None = None  # non-deterministic; excluded from digest
    digest: str = ""

    def core(self) -> dict[str, Any]:
        """Deterministic content: everything except measured latency and the digest itself."""
        return {
            "decision_id": self.decision_id,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "tenant_id": self.tenant_id,
            "lender_id": self.lender_id,
            "borrower_id": self.borrower_id,
            "call_id": self.call_id,
            "session_id": self.session_id,
            "event_ts": self.event_ts,
            "decision_type": self.decision_type.value,
            "evaluation_mode": self.evaluation_mode.value,
            "severity": self.severity.value,
            "violation_observed": self.violation_observed,
            "prevented": self.prevented,
            "counterfactual": self.counterfactual.value if self.counterfactual else None,
            "violated_invariants": self.violated_invariants,
            "obligations": [o.to_dict() for o in self.obligations],
            "policy_version": self.policy_version,
            "financial_snapshot_version": self.financial_snapshot_version,
            "evidence_references": self.evidence_references,
            "semantic_findings": self.semantic_findings,
            "model_provenance": self.model_provenance,
            "reason_codes": self.reason_codes,
            "state_transition": self.state_transition,
            "recommended_remediation": self.recommended_remediation,
            "kernel_version": self.kernel_version,
            "context_complete": self.context_complete,
        }

    def seal(self) -> Decision:
        self.digest = sha256_hex(canonical_json(self.core()))
        return self

    def to_dict(self) -> dict[str, Any]:
        d = self.core()
        d["digest"] = self.digest
        d["evaluation_latency_us"] = self.evaluation_latency_us
        return d


def decision_id_for(tenant_id: str, event_id: str, mode: Mode, policy_version: str) -> str:
    """Deterministic decision identifier (replay-stable, no randomness, no wall clock)."""
    return "dec_" + sha256_hex(f"{tenant_id}|{event_id}|{mode.value}|{policy_version}")[:24]
