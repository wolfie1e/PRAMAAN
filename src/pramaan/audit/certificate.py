"""Independent decision-certificate checker.

Every decision PRAMAAN emits is a *certificate*: it lists the obligations it discharged, their status,
enforcement and evidence, and a digest over all of it. This module re-derives the verdict from the
certificate alone, using a deliberately separate implementation of the arbitration rules (it imports
nothing from ``pramaan.kernel``), so a bug or tampering in the kernel's arbitration shows up as a
certificate that does not check.

It verifies, per decision dict (as written to the audit log):

1. the digest matches the canonical content (tamper evidence);
2. ``violated_invariants`` and ``reason_codes`` are exactly what the obligations imply;
3. the decision type and counterfactual follow from the obligations by the precedence
   BLOCK > DEFER > ESCALATE > ALLOW, with probabilistic obligations capped at ESCALATE;
4. Mode A never claims ``prevented``; Mode B never reports a counterfactual;
5. every violated obligation is backed by evidence somewhere in the certificate (INV-23);
6. the policy and kernel versions are stamped.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any

_FAIL = ("VIOLATED", "UNKNOWN")
_VOLATILE = ("digest", "evaluation_latency_us")


def _digest(d: dict[str, Any]) -> str:
    core = {k: v for k, v in d.items() if k not in _VOLATILE}
    return hashlib.sha256(
        json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode(
            "utf-8"
        )
    ).hexdigest()


def _outcome(obligations: list[dict[str, Any]]) -> str:
    effective = []
    for o in obligations:
        if o["status"] not in _FAIL:
            continue
        e = o["enforcement"]
        if not o.get("deterministic", True) and e in ("BLOCK", "DEFER"):
            e = "ESCALATE"
        effective.append(e)
    for level in ("BLOCK", "DEFER", "ESCALATE"):
        if level in effective:
            return level
    return "ALLOW"


def check(d: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    obs = d.get("obligations", [])
    if d.get("digest") != _digest(d):
        errs.append("DIGEST_MISMATCH")
    violated = [o for o in obs if o["status"] == "VIOLATED"]
    failing = [o for o in obs if o["status"] in _FAIL]
    if sorted({o["invariant"] for o in violated}) != list(d.get("violated_invariants", [])):
        errs.append("VIOLATED_INVARIANTS_INCONSISTENT")
    if sorted({o["reason_code"] for o in failing}) != list(d.get("reason_codes", [])):
        errs.append("REASON_CODES_INCONSISTENT")
    outcome = _outcome(obs)
    if d.get("evaluation_mode") == "ENFORCEMENT":
        if d.get("decision_type") != outcome:
            errs.append(f"DECISION_NOT_DERIVABLE expected={outcome} got={d.get('decision_type')}")
        if d.get("counterfactual") is not None:
            errs.append("COUNTERFACTUAL_IN_ENFORCEMENT_MODE")
        if d.get("prevented") != (outcome != "ALLOW" and bool(failing)):
            errs.append("PREVENTED_FLAG_INCONSISTENT")
    else:
        flagged = bool(failing) or outcome != "ALLOW"
        if d.get("decision_type") != ("FLAG_FOR_AUDIT" if flagged else "ALLOW"):
            errs.append(
                f"DECISION_NOT_DERIVABLE expected={'FLAG_FOR_AUDIT' if flagged else 'ALLOW'} "
                f"got={d.get('decision_type')}"
            )
        if d.get("counterfactual") != outcome:
            errs.append(f"COUNTERFACTUAL_NOT_DERIVABLE expected={outcome} got={d.get('counterfactual')}")
        if d.get("prevented"):
            errs.append("RETROSPECTIVE_DECISION_CLAIMS_PREVENTION")
        if d.get("violation_observed") != bool(violated):
            errs.append("VIOLATION_OBSERVED_INCONSISTENT")
    if violated and not (d.get("evidence_references") or any(o.get("evidence") for o in violated)):
        errs.append("VIOLATION_WITHOUT_EVIDENCE")
    if not d.get("policy_version") or not d.get("kernel_version"):
        errs.append("UNSTAMPED_VERSION")
    return errs


def check_all(decisions: Iterable[Any]) -> dict[str, Any]:
    bad: list[dict[str, Any]] = []
    checked = failed = 0
    for record in decisions:
        checked += 1
        d = record if isinstance(record, dict) else {}
        try:
            errors = check(d)
        except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
            errors = ["MALFORMED_CERTIFICATE"]
        if errors:
            failed += 1
            if len(bad) < 20:
                bad.append(
                    {"decision_id": d.get("decision_id"), "event_id": d.get("event_id"), "errors": errors}
                )
    return {"checked": checked, "failed": failed, "examples": bad}
