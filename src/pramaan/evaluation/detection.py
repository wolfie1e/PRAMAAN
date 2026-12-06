"""Detection quality against generator ground truth (labels the kernel never sees).

Unit of evaluation: ``(tenant, session, invariant)``.

* a label is *detected* when some decision in that session reports the invariant as violated;
* a reported ``(session, invariant)`` without a matching label is a *false positive*;
* clean-call false-alarm rate = sessions with no injected fault that nevertheless have a violation.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from pramaan.domain.decisions import Decision
from pramaan.sim.world import Label


@dataclass(slots=True)
class DetectionReport:
    labels: int = 0
    detected: int = 0
    per_fault: dict[str, dict[str, int]] = field(default_factory=dict)
    per_invariant: dict[str, dict[str, int]] = field(default_factory=dict)
    false_positives: int = 0
    fp_examples: list[dict[str, Any]] = field(default_factory=list)
    miss_examples: list[dict[str, Any]] = field(default_factory=list)
    sessions: int = 0
    clean_sessions: int = 0
    clean_sessions_flagged: int = 0

    def to_dict(self) -> dict[str, Any]:
        def pr(d: dict[str, int]) -> dict[str, Any]:
            tp, fn, fp = d.get("tp", 0), d.get("fn", 0), d.get("fp", 0)
            return {
                **d,
                "recall": round(tp / (tp + fn), 4) if tp + fn else None,
                "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            }

        return {
            "labels": self.labels,
            "detected": self.detected,
            "recall": round(self.detected / self.labels, 4) if self.labels else None,
            "false_positive_pairs": self.false_positives,
            "sessions": self.sessions,
            "clean_sessions": self.clean_sessions,
            "clean_sessions_flagged": self.clean_sessions_flagged,
            "clean_false_alarm_rate": round(self.clean_sessions_flagged / self.clean_sessions, 5)
            if self.clean_sessions
            else None,
            "per_fault": {k: pr(v) for k, v in sorted(self.per_fault.items())},
            "per_invariant": {k: pr(v) for k, v in sorted(self.per_invariant.items())},
            "fp_examples": self.fp_examples[:10],
            "miss_examples": self.miss_examples[:10],
        }


def evaluate(
    decisions: list[Decision], labels: list[Label], sessions: set[tuple[str, str]]
) -> DetectionReport:
    flagged: dict[tuple[str, str], set[str]] = defaultdict(set)
    reasons: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for d in decisions:
        if d.session_id is None:
            continue
        for inv in d.violated_invariants:
            k = (d.tenant_id, d.session_id)
            flagged[k].add(inv)
            reasons[(d.tenant_id, d.session_id, inv)].extend(d.reason_codes)
    expected: dict[tuple[str, str], set[str]] = defaultdict(set)
    rep = DetectionReport(sessions=len(sessions))
    for lb in labels:
        k = (lb.tenant_id, lb.session_id)
        f = rep.per_fault.setdefault(lb.fault, {"tp": 0, "fn": 0})
        hit = all(inv in flagged.get(k, set()) for inv in lb.invariants)
        rep.labels += 1
        if hit:
            rep.detected += 1
            f["tp"] += 1
        else:
            f["fn"] += 1
            rep.miss_examples.append(
                {
                    "session": k[1],
                    "fault": lb.fault,
                    "expected": list(lb.invariants),
                    "flagged": sorted(flagged.get(k, set())),
                }
            )
        expected[k].update(lb.secondary)
        for inv in lb.invariants:
            expected[k].add(inv)
            pi = rep.per_invariant.setdefault(inv, {"tp": 0, "fn": 0, "fp": 0})
            pi["tp" if inv in flagged.get(k, set()) else "fn"] += 1
    labelled_sessions = set(expected)
    for k, invs in flagged.items():
        for inv in invs - expected.get(k, set()):
            rep.false_positives += 1
            rep.per_invariant.setdefault(inv, {"tp": 0, "fn": 0, "fp": 0})["fp"] += 1
            rep.fp_examples.append(
                {"session": k[1], "invariant": inv, "reasons": sorted(set(reasons[(k[0], k[1], inv)]))}
            )
    clean = sessions - labelled_sessions
    rep.clean_sessions = len(clean)
    rep.clean_sessions_flagged = sum(1 for k in clean if flagged.get(k))
    return rep
