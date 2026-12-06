"""Replay: determinism checks (INV-24) and explainable what-if diffs across policy versions."""

from __future__ import annotations

import random
from datetime import datetime
from typing import Any

from pramaan.domain.decisions import Decision, Mode, Status
from pramaan.domain.events import Event
from pramaan.ingestion.sequencer import sequence
from pramaan.kernel.engine import Engine
from pramaan.policy.resolver import PolicyStore
from pramaan.semantic.evaluator import SemanticEvaluator


def run_engine(
    events: list[Event],
    store: PolicyStore,
    semantic: SemanticEvaluator,
    *,
    policy_at: datetime | None = None,
    mode: Mode = Mode.RETROSPECTIVE,
) -> list[Decision]:
    ordered, _q, _r = sequence(events)
    return Engine(store, semantic, mode=mode, policy_at=policy_at, measure_latency=False).run(ordered)


def determinism_check(
    events: list[Event], store: PolicyStore, semantic: SemanticEvaluator, *, shuffles: int = 3, seed: int = 24
) -> dict[str, Any]:
    """INV-24: identical (multi)set of events + identical policy => identical decision digests,
    regardless of the arrival order of the input."""
    base = [d.digest for d in run_engine(events, store, semantic)]
    rng = random.Random(seed)
    mismatches = 0
    for _ in range(shuffles):
        evs = list(events)
        rng.shuffle(evs)
        if [d.digest for d in run_engine(evs, store, semantic)] != base:
            mismatches += 1
    return {
        "decisions": len(base),
        "shuffled_replays": shuffles,
        "mismatching_replays": mismatches,
        "deterministic": mismatches == 0,
        "digest_of_digests": __import__("hashlib").sha256("".join(base).encode()).hexdigest(),
    }


def _violated_rules(d: Decision) -> set[str]:
    return {o.rule_id for o in d.obligations if o.status is Status.VIOLATED}


def diff(a: list[Decision], b: list[Decision], *, label_a: str = "A", label_b: str = "B") -> dict[str, Any]:
    """Explain how decisions change between two runs over the same events."""
    ia = {d.event_id: d for d in a}
    ib = {d.event_id: d for d in b}
    changes = []
    for eid in sorted(set(ia) | set(ib)):
        da, db = ia.get(eid), ib.get(eid)
        ta = da.decision_type.value if da else "NO_DECISION"
        tb = db.decision_type.value if db else "NO_DECISION"
        ca = da.counterfactual.value if da and da.counterfactual else ta
        cb = db.counterfactual.value if db and db.counterfactual else tb
        ra, rb = (_violated_rules(da) if da else set()), (_violated_rules(db) if db else set())
        if ta == tb and ca == cb and ra == rb:
            continue
        changes.append(
            {
                "event_id": eid,
                "event_type": (da or db).event_type,  # type: ignore[union-attr]
                "event_ts": (da or db).event_ts,  # type: ignore[union-attr]
                label_a: {
                    "decision": ta,
                    "counterfactual": ca,
                    "policy_version": da.policy_version if da else None,
                    "violated_invariants": da.violated_invariants if da else [],
                },
                label_b: {
                    "decision": tb,
                    "counterfactual": cb,
                    "policy_version": db.policy_version if db else None,
                    "violated_invariants": db.violated_invariants if db else [],
                },
                "rules_only_in_" + label_a: sorted(ra - rb),
                "rules_only_in_" + label_b: sorted(rb - ra),
                "explanation": _explain(ra - rb, rb - ra, label_a, label_b),
            }
        )
    return {"events_compared": len(set(ia) | set(ib)), "changed": len(changes), "changes": changes}


def _explain(only_a: set[str], only_b: set[str], la: str, lb: str) -> str:
    parts = []
    if only_a:
        parts.append(f"violated under {la} only: " + ", ".join(sorted(only_a)))
    if only_b:
        parts.append(f"violated under {lb} only: " + ", ".join(sorted(only_b)))
    return (
        "; ".join(parts) or "decision changed without rule-level difference (evidence / arbitration change)"
    )


def policy_diff(
    events: list[Event], store: PolicyStore, semantic: SemanticEvaluator, at_a: datetime, at_b: datetime
) -> dict[str, Any]:
    a = run_engine(events, store, semantic, policy_at=at_a)
    b = run_engine(events, store, semantic, policy_at=at_b)
    la, lb = f"policy@{at_a.date().isoformat()}", f"policy@{at_b.date().isoformat()}"
    out = diff(a, b, label_a=la, label_b=lb)
    out["policy_a"] = sorted({d.policy_version for d in a})
    out["policy_b"] = sorted({d.policy_version for d in b})
    return out
