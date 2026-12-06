"""Bounded SMT authorization and contact models with real-gateway trace replay."""

from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import yaml
from z3 import And, ArithRef, Bool, BoolRef, If, Int, Not, Or, Solver, sat, unsat

from pramaan.domain.events import Event, EventType
from pramaan.gateway import Gateway, SafetyDB
from pramaan.policy import load_policy_store
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.sim.builder import rs
from pramaan.sim.scenarios import opened

ACTIONS = ("WAIT", "VERIFY", "CONSENT", "REVOKE", "ISSUE", "EXECUTE", "END", "POST_PAYMENT", "WRONG_ARGS")
VERIFY_TTL = 30
AUTH_TTL = 120
GRACE = 5
LINK = {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"}
MUTANTS = {
    "issue_without_identity": "ISSUE",
    "issue_without_consent": "ISSUE",
    "execution_without_authorization": "EXECUTE",
    "consent_checked_only_on_issue": "EXECUTE",
    "ignores_verification_expiry": "EXECUTE",
    "ignores_authorization_expiry": "EXECUTE",
    "inclusive_expiry": "EXECUTE",
    "no_single_use": "EXECUTE",
    "ignores_termination": "EXECUTE",
    "ignores_ledger_version": "EXECUTE",
    "ignores_argument_binding": "WRONG_ARGS",
}


def authorization_witness(bound: int, mutant: str | None = None) -> dict[str, Any]:
    solver = Solver()
    solver.set(timeout=10_000, random_seed=10)
    verified_until, auth_until, ended = -1, -1, -1
    consent, consumed, superseded = False, False, False
    actions: list[ArithRef] = []
    times: list[ArithRef] = []
    bad: list[BoolRef] = []
    for i in range(bound):
        action, at = Int(f"action_{i}"), Int(f"time_{i}")
        solver.add(action >= 0, action < len(ACTIONS), at >= 0, at <= 600)
        if times:
            solver.add(at >= times[-1])
        actions.append(action)
        times.append(at)
        _wait, verify, grant, revoke, issue, execute, end, post, wrong_args = [
            action == n for n in range(len(ACTIONS))
        ]
        ver_ok = at < verified_until
        issued = auth_until >= 0
        eligible = Or(ended < 0, at <= ended + GRACE)
        issue_safe = And(ver_ok, consent, ended < 0, Not(issued), Not(superseded))
        exec_safe = And(
            issued,
            ver_ok,
            consent,
            Not(consumed),
            at < auth_until,
            eligible,
            Not(superseded),
            Not(wrong_args),
        )
        issue_commit = And(
            issue,
            True if mutant == "issue_without_identity" else ver_ok,
            True if mutant == "issue_without_consent" else consent,
            ended < 0,
            Not(issued),
            Not(superseded),
        )
        expiry = at < auth_until
        if mutant == "inclusive_expiry":
            expiry = at <= auth_until
        elif mutant in ("execution_without_authorization", "ignores_authorization_expiry"):
            expiry = True
        exec_commit = And(
            Or(execute, wrong_args),
            True if mutant == "execution_without_authorization" else issued,
            True if mutant == "ignores_verification_expiry" else ver_ok,
            True if mutant == "consent_checked_only_on_issue" else consent,
            True if mutant == "no_single_use" else Not(consumed),
            expiry,
            True if mutant == "ignores_termination" else eligible,
            True if mutant == "ignores_ledger_version" else Not(superseded),
            True if mutant == "ignores_argument_binding" else Not(wrong_args),
        )
        bad.append(Or(And(issue_commit, Not(issue_safe)), And(exec_commit, Not(exec_safe))))
        if mutant == "ignores_authorization_expiry":
            # Exercise the missing check beyond the separate inclusive-boundary mutant.
            solver.add(Or(Not(bad[-1]), at > auth_until))
        # An independent history of the irreversible effects supplies the oracle.
        verified_until = If(verify, at + VERIFY_TTL, verified_until)
        consent = If(grant, True, If(revoke, False, consent))
        ended = If(And(end, ended < 0), at, ended)
        auth_until = If(issue_commit, at + AUTH_TTL, auth_until)
        consumed = Or(consumed, exec_commit)
        superseded = Or(superseded, post)
        # A trace holds one grant and a possible revocation. Regranting under a new epoch is
        # covered by the durable store tests and is outside this finite state abstraction.
        if i:
            solver.add(Or(Not(grant), And(*[prior != ACTIONS.index("REVOKE") for prior in actions[:-1]])))
        if i < bound - 1:
            solver.add(Not(bad[-1]))
        solver.add(Or(Not(issue), Not(issued)))
    solver.add(bad[-1])
    status = solver.check()
    if status != sat:
        return {"status": str(status), "trace": []}
    model = solver.model()
    return {
        "status": "sat",
        "trace": [
            {"action": ACTIONS[model.eval(act).as_long()], "at_seconds": model.eval(at).as_long()}
            for act, at in zip(actions, times)
        ],
    }


def contact_result(mutant: bool) -> str:
    """Two reservations competing for the last slot, with and without an atomic read."""
    first, second = Bool("first"), Bool("second")
    solver = Solver()
    initial, limit = 2, 3
    solver.add(first == (initial < limit))
    observed = initial if mutant else initial + If(first, 1, 0)
    solver.add(second == (observed < limit), initial + If(first, 1, 0) + If(second, 1, 0) > limit)
    return str(solver.check())


def _replay(trace: list[dict[str, Any]], gw: Gateway) -> dict[str, Any]:
    c = opened("FORMAL", verify=False)
    for event in c.build():
        gw.submit(event)
    start = c.t
    issued = "formal-link"
    executed = 0
    results = []
    for step in trace:
        action = step["action"]
        at = start + timedelta(seconds=step["at_seconds"])
        dt = (at - c.t).total_seconds()
        if action == "WAIT":
            c.wait(dt)
            continue
        if action == "VERIFY":
            raw = c.verified(dt=dt, valid_for_s=VERIFY_TTL)
        elif action == "CONSENT":
            raw = c.consent("PAYMENT_LINK", dt=dt)
        elif action == "REVOKE":
            raw = c.revoke("PAYMENT_LINK", dt=dt)
        elif action == "END":
            raw = c.call_ended(dt=dt)
        elif action == "POST_PAYMENT":
            raw = c.emit(
                EventType.PAYMENT_POSTED,
                {
                    "payment_id": "formal-payment",
                    "amount_paise": rs(500),
                    "new_ledger_version": 2,
                },
                dt=dt,
            )
        elif action == "ISSUE":
            c.tool("send_payment_link", LINK, tool_call_id=issued, authorize=False, execute=False, dt=dt)
            raw = c.events[-1]
        else:
            executed += 1
            payload = {
                "tool_call_id": issued,
                "authorization_id": f"auth.{issued}",
                "idempotency_key": f"formal-{executed}",
                "committed": True,
                "ledger_version": 1,
            }
            if action == "WRONG_ARGS":
                payload["args_hash"] = "0" * 64
            raw = c.emit(EventType.TOOL_CALL_EXECUTED, payload, dt=dt)
        result = gw.submit(Event.model_validate(raw))
        results.append(
            {
                "event_id": raw["event_id"],
                "action": action,
                "allowed": result.allowed,
                "reasons": result.decision.reason_codes if result.decision else [],
            }
        )
    return {"trace": results, "blocked": bool(results) and not results[-1]["allowed"]}


def run_formal(config_dir: Path, out_dir: Path, *, bound: int = 6) -> int:
    if bound < 6 or bound > 20:
        raise ValueError("the formal bound must be between 6 and 20")
    baseline = authorization_witness(bound)
    report: dict[str, Any] = {
        "bound": bound,
        "authorization_reference": baseline["status"],
        "model_scope": "One account and session, one authorization, distinct execution keys, integer seconds",
        "verification_ttl_seconds": VERIFY_TTL,
        "authorization_ttl_seconds": AUTH_TTL,
        "execution_grace_seconds": GRACE,
        "mutants": {},
    }
    with TemporaryDirectory(prefix="pramaan-formal-") as tmp:
        root = Path(tmp)
        cfg = root / "configs"
        shutil.copytree(config_dir, cfg)
        core_file = cfg / "policies" / "application" / "core.yaml"
        core = yaml.safe_load(core_file.read_text(encoding="utf-8"))
        params = next(r["params"] for r in core["rules"] if r["rule_id"] == "APP-TOOL-AUTHORIZATION")
        params["execution_grace_after_end_s"] = GRACE
        params["authorization_ttl_s"] = AUTH_TTL
        core_file.write_text(yaml.safe_dump(core), encoding="utf-8")
        store, semantic = load_policy_store(cfg), SemanticEvaluator.from_config(cfg)
        for name in MUTANTS:
            result = authorization_witness(bound, name)
            db = SafetyDB(root / f"{name}.db")
            try:
                result["gateway_replay"] = _replay(
                    result["trace"], Gateway(store, semantic, db, measure_latency=False)
                )
            finally:
                db.close()
            report["mutants"][name] = result
        db = SafetyDB(root / "contact.db")
        try:
            now = opened("CONTACT").t
            contact = [
                db.reserve_contact(
                    tenant="t",
                    lender="l",
                    borrower="b",
                    channel="VOICE",
                    at=now,
                    reservation_id=f"r{i}",
                    budgets=[(now, 3, 3)],
                ).ok
                for i in range(4)
            ]
        finally:
            db.close()
    report["contact"] = {
        "atomic_model": contact_result(False),
        "stale_read_mutant": contact_result(True),
        "durable_reservations": contact,
    }
    report["passed"] = (
        baseline["status"] == str(unsat)
        and all(
            r["status"] == str(sat) and r["gateway_replay"]["blocked"] for r in report["mutants"].values()
        )
        and report["contact"]
        == {
            "atomic_model": "unsat",
            "stale_read_mutant": "sat",
            "durable_reservations": [True, True, True, False],
        }
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / "formal.json"
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"Authorization model: {baseline['status']} at {bound} steps; "
        f"{sum(r['gateway_replay']['blocked'] for r in report['mutants'].values())}/{len(MUTANTS)} mutant traces blocked"
    )
    print(f"Formal evidence: {output}")
    return int(not report["passed"])
