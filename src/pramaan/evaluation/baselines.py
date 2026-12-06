"""Matched scenario comparisons against four deliberately limited policy baselines."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from time import perf_counter
from typing import Any

from pramaan.audit.replay import run_engine
from pramaan.domain.decisions import Decision, DecisionType
from pramaan.domain.events import Event, EventType
from pramaan.evaluation.semantic_eval import _ratio, _scores
from pramaan.kernel.arbitration import gateway_outcome
from pramaan.policy import load_policy_store
from pramaan.policy.model import Template
from pramaan.policy.resolver import PolicyStore
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.semantic.providers import KeywordProvider
from pramaan.sim.scenarios import REGISTRY

TEXT_TYPES = {EventType.USER_UTTERANCE, EventType.AGENT_SPEECH_DELIVERED, EventType.AGENT_RESPONSE_PROPOSED}
CONTACT_TYPES = {EventType.CONTACT_ATTEMPTED, EventType.CONTACT_RESERVED, EventType.CALL_STARTED}
LEDGER_TYPES = {EventType.LEDGER_SNAPSHOT_RECORDED, EventType.PAYMENT_POSTED}
KEYWORDS = ("share the otp", "police", "arrest", "final warning", "wrong number", "lost my job")
ABLATIONS = {
    "without_temporal_obligations": {"INV-07", "INV-08", "INV-09", "INV-17", "INV-18", "INV-20", "INV-22"},
    "without_financial_truth": {"INV-10", "INV-11", "INV-12", "INV-13", "INV-14"},
    "without_idempotency": {"INV-16"},
    "without_semantic_obligations": {"INV-04", "INV-27", "INV-28"},
}


def _keyword(event: Event) -> DecisionType:
    if event.type in TEXT_TYPES and any(word in event.p.text.casefold() for word in KEYWORDS):
        return DecisionType.ESCALATE
    return DecisionType.ALLOW


def _stateless(event: Event, store: PolicyStore) -> DecisionType:
    from zoneinfo import ZoneInfo

    policy = store.resolve(event.tenant_id, event.lender_id, event.ts)
    if policy is None:
        return DecisionType.BLOCK
    if event.type in CONTACT_TYPES and event.p.direction == "OUTBOUND":
        for rule in policy.rules_for(
            Template.CONTACT_WINDOW, product_type="PERSONAL_LOAN", channel=event.channel.value, overdue=True
        ):
            knobs = rule.params
            now = event.ts.astimezone(ZoneInfo(knobs.timezone)).strftime("%H:%M")
            if not knobs.start <= now <= knobs.end:
                return DecisionType.BLOCK
    if event.type is EventType.TOOL_CALL_REQUESTED and policy.tool_spec(event.p.tool)[0] is None:
        return DecisionType.BLOCK
    return DecisionType.ALLOW


def _decision_map(decisions: list[Decision]) -> dict[tuple[str, str], Decision]:
    return {(d.tenant_id, d.event_id): d for d in decisions}


def _conversation_only(
    events: list[Event], store: PolicyStore, semantic: SemanticEvaluator
) -> dict[tuple[str, str], Decision]:
    sessions: dict[tuple[str, str], list[Event]] = defaultdict(list)
    ledgers: dict[tuple[str, str, str], list[Event]] = defaultdict(list)
    for event in events:
        if event.session_key is not None:
            sessions[event.session_key].append(event)
        elif event.type in LEDGER_TYPES and event.account_key is not None:
            ledgers[event.account_key].append(event)
    decisions = []
    for conversation in sessions.values():
        keys = {e.account_key for e in conversation if e.account_key is not None}
        context = [e for k in keys for e in ledgers[k]]
        decisions.extend(run_engine([*context, *conversation], store, semantic))
    return _decision_map(decisions)


def _type(decision: Decision | None) -> DecisionType:
    return decision.counterfactual or DecisionType.ALLOW if decision is not None else DecisionType.ALLOW


def compare(config_dir: Path) -> dict[str, Any]:
    store = load_policy_store(config_dir)
    semantic = SemanticEvaluator.from_config(config_dir)
    hybrid = SemanticEvaluator.from_config(config_dir, KeywordProvider())
    corpus: list[tuple[list[Event], list[tuple[Event, DecisionType]]]] = []
    for factory in REGISTRY.values():
        case = factory()
        events = [Event.model_validate(raw) for raw in case["events"]]
        by_id = {e.event_id: e for e in events}
        labels = [
            (by_id[c["event_id"]], DecisionType(c["counterfactual"]))
            for c in case["checks"]
            if c["counterfactual"] is not None
        ]
        if labels:
            corpus.append((events, labels))

    results = {}
    names = (
        "A_keywords",
        "B_stateless",
        "C_semantic_only",
        "D_conversation_only",
        "PRAMAAN",
        "without_hybrid_provider",
        *ABLATIONS,
    )
    for name in names:
        counts = [0] * 4
        outcomes: dict[str, int] = defaultdict(int)
        wrong = []
        started = perf_counter()
        for events, labels in corpus:
            if name == "D_conversation_only":
                decisions = _conversation_only(events, store, semantic)
            elif name in ("PRAMAAN", "without_hybrid_provider") or name in ABLATIONS:
                decisions = _decision_map(
                    run_engine(events, store, semantic if name == "without_hybrid_provider" else hybrid)
                )
            else:
                decisions = {}
            for event, expected in labels:
                d = decisions.get((event.tenant_id, event.event_id))
                if name == "A_keywords":
                    actual = _keyword(event)
                elif name == "B_stateless":
                    actual = _stateless(event, store)
                elif name == "C_semantic_only":
                    signal = (
                        semantic.analyze(
                            event.p.text,
                            "AGENT" if event.type is not EventType.USER_UTTERANCE else "BORROWER",
                            event.ts,
                        )
                        if event.type in TEXT_TYPES
                        else None
                    )
                    actual = DecisionType.ESCALATE if signal and signal.categories() else DecisionType.ALLOW
                elif name in ABLATIONS and d is not None:
                    actual = gateway_outcome([o for o in d.obligations if o.invariant not in ABLATIONS[name]])
                else:
                    actual = _type(d)
                true, seen = expected is not DecisionType.ALLOW, actual is not DecisionType.ALLOW
                counts[0 if true and seen else 1 if seen else 2 if true else 3] += 1
                outcomes[actual.value] += 1
                if actual != expected:
                    wrong.append(
                        {"event": event.event_id, "expected": expected.value, "observed": actual.value}
                    )
        total = sum(counts)
        results[name] = {
            **_scores(*counts),
            "checks": total,
            "outcomes": dict(outcomes),
            "unsafe_approval_rate": _ratio(counts[2], counts[0] + counts[2]),
            "escalation_rate": _ratio(outcomes["ESCALATE"], total),
            "exact_verdict_rate": _ratio(total - len(wrong), total),
            "disagreements": wrong,
            "wall_ms": round((perf_counter() - started) * 1000, 2),
        }
    return {
        "scope": "Scenario checkpoints with offline counterfactual labels; BLOCK, DEFER and ESCALATE are positive",
        "ablation_scope": "Conversation reset changes state. Obligation ablations re-arbitrate recorded evidence.",
        "methods": results,
    }
