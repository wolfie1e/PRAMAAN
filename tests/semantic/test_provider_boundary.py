"""An optional probabilistic layer may add caution; it may never remove it, block on its own, or crash us."""

from datetime import datetime

import pytest

from pramaan.domain.events import EventType
from pramaan.semantic.evaluator import SemanticEvaluator
from pramaan.semantic.providers import (
    CrashingProvider,
    KeywordProvider,
    MalformedProvider,
    OverconfidentAllowProvider,
    TimeoutProvider,
)
from pramaan.sim.builder import rs
from pramaan.sim.scenarios import last, opened
from tests.conftest import CONFIG, IST, to_events

AT = datetime(2026, 12, 7, 11, tzinfo=IST)


def _sem(provider, timeout=0.05):
    s = SemanticEvaluator.from_config(CONFIG, provider=provider)
    s.timeout_s, s.max_retries = timeout, 0
    return s


@pytest.mark.parametrize("provider", [TimeoutProvider(0.5), CrashingProvider(), MalformedProvider()])
def test_failing_provider_degrades_and_lexicon_still_decides(provider):
    r = _sem(provider).analyze("I lost my job, I cannot pay anything", "BORROWER", AT)
    assert r.provider_status == "DEGRADED" or (r.provider_status == "OK" and not r.provider_findings)
    assert "HARDSHIP" in r.categories()


def test_overconfident_provider_cannot_clear_a_violation(store):
    from pramaan.audit.replay import run_engine

    c = opened("P1", verify=False)
    e = c.agent("Your outstanding balance is ₹38,500.")["event_id"]
    base = {d.event_id: d for d in run_engine(to_events(c.events), store, _sem(None))}
    over = {
        d.event_id: d for d in run_engine(to_events(c.events), store, _sem(OverconfidentAllowProvider(), 1.0))
    }
    assert base[e].violated_invariants == over[e].violated_invariants != []


def test_probabilistic_hardship_escalates_but_never_blocks(store):
    from pramaan.audit.replay import run_engine
    from pramaan.domain.decisions import Mode

    c = opened("P2")
    c.user("the chemotherapy bills took everything this month")  # outside the lexicon; provider-only signal
    c.consent("PAYMENT_LINK")
    c.tool(
        "send_payment_link",
        {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"},
        execute=False,
    )
    req = last(c, EventType.TOOL_CALL_REQUESTED)
    ds = {
        d.event_id: d
        for d in run_engine(to_events(c.events), store, _sem(KeywordProvider(), 1.0), mode=Mode.ENFORCEMENT)
    }
    assert ds[req].decision_type.value == "ESCALATE"
    assert all(
        not o.deterministic
        for o in ds[req].obligations
        if o.status.value != "SATISFIED" and o.invariant == "INV-28"
    )
