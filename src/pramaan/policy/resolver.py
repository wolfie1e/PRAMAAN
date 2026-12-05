"""Effective-date resolution, applicability filtering and policy fingerprinting.

Composition semantics (the key design decision, see docs/adr/0003-policy-conjunction.md):

    An action is compliant iff it satisfies EVERY applicable rule from EVERY active pack.

Layers therefore compose by *conjunction*. There is no override mechanism: a lender pack can only add
constraints, never relax a regulatory one, and precedence questions ("which window wins?") disappear -
the most restrictive constraint always binds because all of them are checked. Each obligation cites the
exact rule and pack version it came from.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pramaan.domain.decisions import Enforcement, Severity
from pramaan.domain.events import STATE_ASSERTING_TYPES, Channel, Event, EventType, Provenance
from pramaan.policy.model import (
    ContactWindowParams,
    PolicyPack,
    Template,
    TenantConfig,
    ToolAuthorizationParams,
    ToolSpec,
)


@dataclass(frozen=True, slots=True)
class EffectiveRule:
    rule_id: str
    pack_id: str
    pack_version: str
    pack_kind: str
    template: Template
    invariant: str
    severity: Severity
    enforcement: Enforcement
    params: Any
    applies: Any
    source_paragraph: str | None
    source_classification: str

    @property
    def ref(self) -> str:
        return f"{self.pack_id}@{self.pack_version}#{self.rule_id}"


@dataclass(slots=True)
class ResolvedPolicy:
    tenant_id: str
    lender_id: str
    entity_type: str
    packs: tuple[tuple[str, str], ...]
    rules: tuple[EffectiveRule, ...]
    policy_version: str
    _cache: dict[tuple[Any, ...], tuple[EffectiveRule, ...]] = field(default_factory=dict)

    def rules_for(
        self,
        template: Template,
        *,
        product_type: str = "PERSONAL_LOAN",
        channel: str = "VOICE",
        overdue: bool = True,
    ) -> tuple[EffectiveRule, ...]:
        key = (template, product_type, channel, overdue)
        hit = self._cache.get(key)
        if hit is None:
            hit = tuple(
                r
                for r in self.rules
                if r.template is template and r.applies.matches(product_type, channel, overdue)
            )
            self._cache[key] = hit
        return hit

    def tool_spec(self, tool: str) -> tuple[ToolSpec | None, int, int, tuple[EffectiveRule, ...]]:
        """Merged tool requirements = union of the requirements of every pack that defines the tool.

        Returns (spec or None if no pack knows the tool, authorization TTL (min), grace (min), rules).
        """
        rules = tuple(r for r in self.rules if r.template is Template.TOOL_AUTHORIZATION)
        specs: list[ToolSpec] = []
        ttl = 3600
        grace = 3600
        for r in rules:
            p: ToolAuthorizationParams = r.params
            ttl = min(ttl, p.authorization_ttl_s)
            grace = min(grace, p.execution_grace_after_end_s)
            if tool in p.tools:
                specs.append(p.tools[tool])
        if not specs:
            return None, ttl, grace, rules
        merged = ToolSpec(
            restricted=any(s.restricted for s in specs),
            requires_verification=any(s.requires_verification for s in specs),
            consent_scopes=sorted({sc for s in specs for sc in s.consent_scopes}),
            requires_fresh_ledger=any(s.requires_fresh_ledger for s in specs),
            blocked_by_dispute=any(s.blocked_by_dispute for s in specs),
            blocked_by_open_escalation=any(s.blocked_by_open_escalation for s in specs),
            blocked_by_hardship=any(s.blocked_by_hardship for s in specs),
            amount_arg=next((s.amount_arg for s in specs if s.amount_arg), None),
            amount_ceiling="TOTAL_DUE" if any(s.amount_ceiling == "TOTAL_DUE" for s in specs) else "NONE",
            destination_arg=next((s.destination_arg for s in specs if s.destination_arg), None),
            settlement_arg=next((s.settlement_arg for s in specs if s.settlement_arg), None),
            waiver_arg=next((s.waiver_arg for s in specs if s.waiver_arg), None),
            grounded_amount_arg=next((s.grounded_amount_arg for s in specs if s.grounded_amount_arg), None),
        )
        return merged, ttl, grace, rules


class TrustRegistry:
    """Which source systems are authoritative for which event types.

    Untrusted events are still *recorded* (they are evidence of an attempt) but can never move
    security-relevant state forward. Transcript-derived content may tighten restrictions (e.g. "don't
    call me tomorrow") but can never loosen them ("I was already verified").
    """

    def __init__(self, sources: dict[str, set[EventType]], authority_sources: set[str]) -> None:
        self.sources = sources
        self.authority_sources = authority_sources

    @classmethod
    def from_mapping(cls, raw: Any) -> TrustRegistry:
        if not isinstance(raw, dict):
            raise ValueError("registry must be a mapping")
        sources: dict[str, set[EventType]] = {}
        for system, types in (raw.get("sources") or {}).items():
            sources[str(system)] = {EventType(t) for t in types}
        authority = {str(s) for s in (raw.get("authority_sources") or [])}
        unknown = authority - set(sources)
        if unknown:
            raise ValueError(f"authority sources not registered: {sorted(unknown)}")
        return cls(sources, authority)

    def is_trusted(self, ev: Event) -> bool:
        allowed = self.sources.get(ev.source.system)
        if allowed is None or ev.type not in allowed:
            return False
        if ev.type in STATE_ASSERTING_TYPES:
            return ev.source.provenance is Provenance.TRUSTED_SYSTEM
        return True

    def is_authority(self, ev: Event) -> bool:
        return self.is_trusted(ev) and ev.source.system in self.authority_sources

    def fingerprint(self) -> dict[str, Any]:
        return {
            "sources": {k: sorted(v) for k, v in sorted(self.sources.items())},
            "authority_sources": sorted(self.authority_sources),
        }


class PolicyStore:
    def __init__(
        self, packs: Iterable[PolicyPack], tenants: dict[str, TenantConfig], trust: TrustRegistry
    ) -> None:
        self.packs: dict[str, list[PolicyPack]] = {}
        for p in packs:
            self.packs.setdefault(p.pack_id, []).append(p)
        for versions in self.packs.values():
            versions.sort(key=lambda p: p.effective_from)
        self.tenants = tenants
        self.trust = trust
        self._cache: dict[tuple[str, str, date], ResolvedPolicy | None] = {}
        self._fingerprints: dict[tuple[str, str], str] = {}

    # ------------------------------------------------------------------ validation
    def validate(self) -> list[str]:
        problems: list[str] = []
        for pack_id, versions in self.packs.items():
            for a, b in itertools.pairwise(versions):
                if a.effective_until is None or a.effective_until > b.effective_from:
                    problems.append(
                        f"{pack_id}: versions {a.pack_version} and {b.pack_version} overlap in effect"
                    )
        for tid, tcfg in self.tenants.items():
            for lid, binding in tcfg.lenders.items():
                for pid in binding.packs:
                    if pid not in self.packs:
                        problems.append(f"tenant {tid}/{lid}: unknown pack {pid}")
                        continue
                    for v in self.packs[pid]:
                        if (
                            "*" not in v.regulated_entity_types
                            and binding.entity_type not in v.regulated_entity_types
                        ):
                            problems.append(
                                f"tenant {tid}/{lid}: pack {pid}@{v.pack_version} does not apply to {binding.entity_type}"
                            )
        if problems:
            return problems
        # Contradiction detection: at every version boundary, the conjunction of contact windows for each
        # channel must be satisfiable (non-empty intersection).
        for tid, tcfg in self.tenants.items():
            for lid, binding in tcfg.lenders.items():
                boundaries = sorted({v.effective_from for pid in binding.packs for v in self.packs[pid]})
                for d in boundaries:
                    resolved = self._resolve_on(tid, lid, d)
                    if resolved is None:
                        continue
                    products = {"PERSONAL_LOAN"} | {
                        pt for r in resolved.rules for pt in r.applies.product_types if pt != "*"
                    }
                    for ch in Channel:
                        for overdue, product in ((o, pt) for o in (True, False) for pt in sorted(products)):
                            windows = [
                                r.params
                                for r in resolved.rules_for(
                                    Template.CONTACT_WINDOW,
                                    product_type=product,
                                    channel=ch.value,
                                    overdue=overdue,
                                )
                            ]
                            if windows:
                                lo = max(w.start for w in windows)
                                hi = min(w.end for w in windows)
                                if lo >= hi:
                                    problems.append(
                                        f"tenant {tid}/{lid} on {d}: contact windows for {ch.value} contradict "
                                        f"(empty intersection {lo}-{hi})"
                                    )
        return problems

    # ------------------------------------------------------------------ resolution
    def _active_version(self, pack_id: str, day: date) -> PolicyPack | None:
        for v in self.packs.get(pack_id, []):
            if v.effective_from <= day and (v.effective_until is None or day < v.effective_until):
                return v
        return None

    def _resolve_on(self, tenant_id: str, lender_id: str, day: date) -> ResolvedPolicy | None:
        key = (tenant_id, lender_id, day)
        if key in self._cache:
            return self._cache[key]
        tcfg = self.tenants.get(tenant_id)
        binding = tcfg.lenders.get(lender_id) if tcfg else None
        if binding is None:
            self._cache[key] = None
            return None
        active: list[PolicyPack] = []
        for pid in binding.packs:
            v = self._active_version(pid, day)
            if v is not None:
                active.append(v)
        rules: list[EffectiveRule] = []
        for pack in active:
            for r in pack.rules:
                rules.append(
                    EffectiveRule(
                        rule_id=r.rule_id,
                        pack_id=pack.pack_id,
                        pack_version=pack.pack_version,
                        pack_kind=pack.kind,
                        template=r.template,
                        invariant=r.invariant,
                        severity=r.severity,
                        enforcement=r.enforcement,
                        params=r.typed_params(),
                        applies=r.applies,
                        source_paragraph=r.source_paragraph,
                        source_classification=pack.source_reference.classification,
                    )
                )
        fp_material = {
            "packs": [p.model_dump(mode="json") for p in active],
            "entity_type": binding.entity_type,
            "trust": self.trust.fingerprint(),
        }
        digest = hashlib.sha256(
            json.dumps(fp_material, sort_keys=True, separators=(",", ":"), default=str).encode()
        ).hexdigest()[:16]
        resolved = ResolvedPolicy(
            tenant_id=tenant_id,
            lender_id=lender_id,
            entity_type=binding.entity_type,
            packs=tuple((p.pack_id, p.pack_version) for p in active),
            rules=tuple(rules),
            policy_version=f"pol_{digest}",
        )
        self._cache[key] = resolved
        return resolved

    def resolve(self, tenant_id: str, lender_id: str, at: datetime) -> ResolvedPolicy | None:
        """Policy in force for ``tenant/lender`` at instant ``at`` (pack-local calendar date)."""
        day = at.astimezone(_IST).date()
        return self._resolve_on(tenant_id, lender_id, day)

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for pid, versions in sorted(self.packs.items()):
            for v in versions:
                out.append(
                    {
                        "pack_id": pid,
                        "pack_version": v.pack_version,
                        "kind": v.kind,
                        "effective_from": v.effective_from.isoformat(),
                        "effective_until": v.effective_until.isoformat() if v.effective_until else None,
                        "entity_types": v.regulated_entity_types,
                        "source": v.source_reference.model_dump(mode="json"),
                        "rules": [
                            {
                                "rule_id": r.rule_id,
                                "template": r.template.value,
                                "invariant": r.invariant,
                                "severity": r.severity.value,
                                "enforcement": r.enforcement.value,
                                "source_paragraph": r.source_paragraph,
                                "params": r.params,
                                "applies": r.applies.model_dump(mode="json"),
                            }
                            for r in v.rules
                        ],
                    }
                )
        return out


_IST = ZoneInfo("Asia/Kolkata")


def window_params(rule: EffectiveRule) -> ContactWindowParams:
    return rule.params  # type: ignore[no-any-return]
