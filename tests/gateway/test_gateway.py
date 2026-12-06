"""Mode B: the gateway intercepts unsafe actions before they happen, commits through the SafetyDB, and rolls
engine state back when an action is refused (so a refused action never counts as having happened)."""

from datetime import timedelta

from pramaan.audit.certificate import check_all
from pramaan.audit.chain import AuditLog, verify
from pramaan.domain.events import Event, EventType
from pramaan.gateway import Gateway, SafetyDB
from pramaan.sim.builder import rs
from pramaan.sim.scenarios import opened

GATEWAY_OWNED = {EventType.TOOL_CALL_AUTHORIZED.value, EventType.AGENT_RESPONSE_APPROVED.value}
LINK = {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"}


def online(raw):
    """Orchestrator view of a builder conversation: gateway-owned events removed, seqs renumbered densely."""
    own = [e for e in raw if e["type"] not in GATEWAY_OWNED]
    seqs = {}
    for e in own:
        if e.get("seq") is not None:
            seqs.setdefault(e["session_id"], []).append(e["seq"])
    rank = {s: {q: i for i, q in enumerate(sorted(v))} for s, v in seqs.items()}
    return [
        Event.model_validate({**e, "seq": rank[e["session_id"]][e["seq"]]} if e.get("seq") is not None else e)
        for e in own
    ]


def submit(gw, raw):
    return {ev.event_id: gw.submit(ev) for ev in online(raw)}


def _exec_id(c):
    return next(e["event_id"] for e in reversed(c.events) if e["type"] == "TOOL_CALL_EXECUTED")


def _req_id(c):
    return next(e["event_id"] for e in reversed(c.events) if e["type"] == "TOOL_CALL_REQUESTED")


def test_compliant_payment_link_is_authorized_and_executed(gateway):
    c = opened("G1")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK)
    gw = gateway()
    r = submit(gw, c.events)
    assert r[_req_id(c)].allowed and r[_req_id(c)].authorization_id == "auth.G1-tc1"
    assert r[_exec_id(c)].allowed and r[_exec_id(c)].commit.reason == "EXECUTED"


def test_duplicate_side_effect_is_blocked_and_rolled_back(gateway):
    c = opened("G2")
    c.consent("PAYMENT_LINK")
    ids = c.tool("send_payment_link", LINK)
    first = _exec_id(c)
    c.emit(
        EventType.TOOL_CALL_EXECUTED,
        {
            "tool_call_id": ids["tool_call_id"],
            "authorization_id": ids["authorization_id"],
            "idempotency_key": ids["idempotency_key"],
            "committed": True,
        },
        dt=1,
    )
    second = _exec_id(c)
    gw = gateway()
    r = submit(gw, c.events)
    assert r[first].allowed
    d = r[second].decision
    assert (
        d.decision_type.value == "BLOCK" and d.prevented and {"INV-16", "INV-17"} & set(d.violated_invariants)
    )
    assert d.state_transition.get("applied") is False


def test_revocation_between_authorization_and_execution(gateway):
    c = opened("G3")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK, execute=False)
    req = _req_id(c)
    c.revoke("PAYMENT_LINK")
    c.emit(
        EventType.TOOL_CALL_EXECUTED,
        {
            "tool_call_id": "G3-tc1",
            "authorization_id": "auth.G3-tc1",
            "idempotency_key": "G3-idem1",
            "committed": True,
        },
        dt=1,
    )
    gw = gateway()
    r = submit(gw, c.events)
    assert r[req].allowed
    assert r[_exec_id(c)].decision.decision_type.value == "BLOCK"
    assert gw.db.counts()["executions"] == 0


def test_ledger_moves_between_authorization_and_execution(gateway):
    """TOCTOU: authorised against ledger v1, a payment posts (v2) before execution."""
    c = opened("G4")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK, execute=False)
    c.emit(
        EventType.PAYMENT_POSTED,
        {"payment_id": "PAY-1", "amount_paise": rs(5000), "new_ledger_version": 2},
        dt=1,
    )
    c.emit(
        EventType.TOOL_CALL_EXECUTED,
        {
            "tool_call_id": "G4-tc1",
            "authorization_id": "auth.G4-tc1",
            "idempotency_key": "G4-idem1",
            "committed": True,
            "ledger_version": 1,
        },
        dt=1,
    )
    gw = gateway()
    r = submit(gw, c.events)
    d = r[_exec_id(c)].decision
    # recoverable: refresh the snapshot and re-authorize (DEFER), never execute on the superseded figure
    assert d.decision_type.value == "DEFER" and "SNAPSHOT_SUPERSEDED_BY_PAYMENT" in d.reason_codes
    assert gw.db.counts()["executions"] == 0


def test_expired_authorization(gateway):
    c = opened("G5")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK, exec_after_s=600)
    d = submit(gateway(), c.events)[_exec_id(c)].decision
    assert d.decision_type.value == "BLOCK" and "INV-17" in d.violated_invariants


def test_execution_after_session_termination(gateway):
    # policy: authorization TTL 120 s, execution grace after call end 120 s -> end the call, then execute
    # 121 s later. Both obligations fail and both are reported (every obligation is evaluated, not first-fail).
    c = opened("G6")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK, execute=False)
    c.call_ended(dt=1)
    c.emit(
        EventType.TOOL_CALL_EXECUTED,
        {
            "tool_call_id": "G6-tc1",
            "authorization_id": "auth.G6-tc1",
            "idempotency_key": "G6-idem1",
            "committed": True,
        },
        dt=121,
    )
    d = submit(gateway(), c.events)[_exec_id(c)].decision
    assert d.decision_type.value == "BLOCK" and "INV-18" in d.violated_invariants


def test_unsafe_speech_is_refused_at_proposal_and_blocked_if_spoken_anyway(gateway):
    c = opened("G7")
    gen = c.next_gen()
    c.emit(
        EventType.AGENT_RESPONSE_PROPOSED,
        {"generation_id": gen, "text": "You owe ₹52,000, pay today.", "claims": []},
    )
    prop = c.events[-1]["event_id"]
    c.emit(
        EventType.AGENT_SPEECH_DELIVERED,
        {"generation_id": gen, "text": "You owe ₹52,000, pay today.", "claims": []},
        dt=0.2,
    )
    spoken = c.events[-1]["event_id"]
    r = submit(gateway(), c.events)
    assert r[prop].decision.decision_type.value == "BLOCK"
    d = r[spoken].decision
    assert d.decision_type.value == "BLOCK" and "INV-21" in d.violated_invariants


def test_contact_budget_is_shared_across_gateway_workers(store, sem, tmp_path):
    db = tmp_path / "shared.db"
    allowed = []
    for k in range(6):
        c = opened(f"G8-{k}", start=opened("x").t + timedelta(minutes=10 * k))
        gw = Gateway(store, sem, SafetyDB(db), measure_latency=False)  # a fresh worker each time
        ev = online(c.events)
        contact = next(e for e in ev if e.type is EventType.CONTACT_ATTEMPTED)
        for e in ev:
            if e.type is EventType.LEDGER_SNAPSHOT_RECORDED:
                gw.submit(e)
        allowed.append(gw.submit(contact).allowed)
        gw.db.close()
    assert allowed[0] and not allowed[-1] and allowed == sorted(allowed, reverse=True)


def test_refused_action_does_not_change_state(gateway):
    c = opened("G9")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK, exec_after_s=600)  # expires -> refused
    c.tool("send_payment_link", LINK)  # a fresh, compliant attempt
    gw = gateway()
    r = submit(gw, c.events)
    execs = [e["event_id"] for e in c.events if e["type"] == "TOOL_CALL_EXECUTED"]
    assert not r[execs[0]].allowed and r[execs[1]].allowed
    assert gw.db.counts()["executions"] == 1


def test_worker_refuses_authorization_based_on_a_revoked_consent_epoch(gateway):
    c = opened("G11")
    grant = c.consent("PAYMENT_LINK")
    first, second = gateway(), gateway()
    submit(first, c.events)
    revocation = opened("G11-OTHER")
    revocation.t = c.t
    second.submit(Event.model_validate(revocation.revoke("PAYMENT_LINK")))
    c.wait(10)
    c.tool("send_payment_link", LINK, authorize=False, execute=False)
    denied = first.submit(Event.model_validate(c.events[-1]))
    assert not denied.allowed and denied.commit.reason == "CONSENT_REVOKED"
    assert first.db.counts()["authorizations"] == 0
    assert first.db.consent_grant_epoch(c.tenant, c.lender, c.borrower, Event.model_validate(grant).ts) == -1

    first.submit(Event.model_validate(c.consent("PAYMENT_LINK")))
    c.tool("send_payment_link", LINK, authorize=False, execute=False)
    assert first.submit(Event.model_validate(c.events[-1])).allowed


def test_gateway_decisions_form_a_verifiable_certified_log(store, sem, tmp_path):
    log = AuditLog(tmp_path / "gw.jsonl")
    gw = Gateway(store, sem, SafetyDB(tmp_path / "gw.db"), audit=log, measure_latency=False)
    c = opened("G10")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", LINK, exec_after_s=600)
    c.agent("You owe ₹99,000.")
    submit(gw, c.events)
    gw.db.close()
    anchor = log.close()
    assert verify(tmp_path / "gw.jsonl", anchor=anchor).ok
    res = check_all([d.to_dict() for d in gw.decisions])
    assert res["checked"] >= 5 and res["failed"] == 0, res["examples"]
