"""Model release gate (simulated agents only).

A candidate agent version is compared against the baseline on the *same* seeded synthetic workload with
fault injection disabled: any violation is therefore attributable to the agent's own behaviour.

Gate rules (all deterministic, all reported):

1. REJECT if the candidate violates any CRITICAL invariant more often than the baseline (zero tolerance);
2. REJECT if the candidate introduces a violation class (invariant) the baseline never exhibits;
3. REJECT if the candidate's overall violating-decision rate exceeds the baseline by > ``tolerance``;
4. otherwise ACCEPT.

This evaluates the *simulated* agents in ``pramaan.sim.world`` only. It makes no claim about any real
production model.
"""

from __future__ import annotations

from typing import Any

from pramaan.audit.replay import run_engine
from pramaan.domain.decisions import Severity
from pramaan.domain.events import Event
from pramaan.policy.resolver import PolicyStore
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim.world import generate


def agent_metrics(
    version: str, store: PolicyStore, semantic: SemanticEvaluator, *, calls: int = 300, seed: int = 15
) -> dict[str, Any]:
    batch = generate(calls, seed=seed, fault_rate=0.0, version=version)
    ds = run_engine([Event.model_validate(e) for e in batch.events], store, semantic)
    by_inv: dict[str, int] = {}
    critical: dict[str, int] = {}
    for d in ds:
        for inv in d.violated_invariants:
            by_inv[inv] = by_inv.get(inv, 0) + 1
        for o in d.obligations:
            if o.status.value == "VIOLATED" and o.severity is Severity.CRITICAL:
                critical[o.invariant] = critical.get(o.invariant, 0) + 1
    violating = sum(1 for d in ds if d.violation_observed)
    return {
        "version": version,
        "calls": calls,
        "seed": seed,
        "decisions": len(ds),
        "violating_decisions": violating,
        "violation_rate": round(violating / len(ds), 6) if ds else 0.0,
        "violations_by_invariant": by_inv,
        "critical_by_invariant": critical,
    }


def gate(baseline: dict[str, Any], candidate: dict[str, Any], *, tolerance: float = 0.0) -> dict[str, Any]:
    reasons = []
    for inv, n in sorted(candidate["critical_by_invariant"].items()):
        if n > baseline["critical_by_invariant"].get(inv, 0):
            reasons.append(
                f"CRITICAL_REGRESSION {inv}: {baseline['critical_by_invariant'].get(inv, 0)} -> {n}"
            )
    new = sorted(set(candidate["violations_by_invariant"]) - set(baseline["violations_by_invariant"]))
    if new:
        reasons.append("NEW_VIOLATION_CLASSES " + ",".join(new))
    if candidate["violation_rate"] > baseline["violation_rate"] + tolerance:
        reasons.append(f"VIOLATION_RATE {baseline['violation_rate']} -> {candidate['violation_rate']}")
    return {
        "decision": "REJECT" if reasons else "ACCEPT",
        "reasons": reasons,
        "baseline": baseline["version"],
        "candidate": candidate["version"],
        "tolerance": tolerance,
    }


def run_gate(
    store: PolicyStore,
    semantic: SemanticEvaluator,
    baseline: str = "v1",
    candidate: str = "v2",
    *,
    calls: int = 300,
    seed: int = 15,
) -> dict[str, Any]:
    b = agent_metrics(baseline, store, semantic, calls=calls, seed=seed)
    c = agent_metrics(candidate, store, semantic, calls=calls, seed=seed)
    return {**gate(b, c), "baseline_metrics": b, "candidate_metrics": c}
