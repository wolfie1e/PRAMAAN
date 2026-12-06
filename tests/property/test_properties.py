"""Property-based tests (Hypothesis): determinism, totality on hostile input, monotonic safety."""

import random
from datetime import datetime

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from pramaan.audit.replay import run_engine
from pramaan.domain.decisions import DecisionType, Enforcement, Obligation, Severity, Status
from pramaan.domain.events import EventType
from pramaan.domain.money import format_inr, rupees_to_paise
from pramaan.ingestion import parse_line
from pramaan.kernel.arbitration import gateway_outcome
from pramaan.semantic.numbers import extract_amounts
from pramaan.sim.builder import rs
from pramaan.sim.scenarios import last, opened
from pramaan.sim.world import generate
from tests.conftest import IST, to_events

SETTINGS = settings(
    max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
RANK = {DecisionType.ALLOW: 0, DecisionType.ESCALATE: 1, DecisionType.DEFER: 2, DecisionType.BLOCK: 3}
_BATCH = to_events(generate(12, seed=3, fault_rate=0.4).events)


@SETTINGS
@given(st.randoms(use_true_random=False))
def test_inv24_decisions_independent_of_arrival_order(store, sem, rnd: random.Random):
    shuffled = list(_BATCH)
    rnd.shuffle(shuffled)
    a = [d.digest for d in run_engine(_BATCH, store, sem)]
    b = [d.digest for d in run_engine(shuffled, store, sem)]
    assert a == b


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.text(max_size=400), st.binary(max_size=400)))
def test_parser_is_total_on_arbitrary_input(line):
    parse_line(line, 1)  # returns an Event or a Quarantined record; never raises


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=300))
def test_amount_extraction_is_total_and_non_negative(text):
    for m in extract_amounts(text):
        assert isinstance(m.paise, int) and m.paise > 0


@settings(max_examples=200, deadline=None)
@given(st.text(max_size=200))
def test_semantic_analysis_is_total(sem, text):
    sem.analyze(text, "BORROWER", datetime(2026, 12, 7, 11, tzinfo=IST))


@settings(max_examples=500, deadline=None)
@given(st.integers(min_value=0, max_value=10**13))
def test_money_round_trip(paise):
    assert rupees_to_paise(format_inr(paise)) == paise


_OB = st.builds(
    lambda s, e, d: Obligation("INV-01", "r", s, Severity.HIGH, e, "R", deterministic=d),
    st.sampled_from(list(Status)),
    st.sampled_from(list(Enforcement)),
    st.booleans(),
)


@settings(max_examples=500, deadline=None)
@given(st.lists(_OB, max_size=6), _OB)
def test_adding_an_obligation_never_weakens_the_outcome(obs, extra):
    assert RANK[gateway_outcome([*obs, extra])] >= RANK[gateway_outcome(obs)]


@SETTINGS
@given(
    st.sampled_from(["voice-orchestrator", "unknown-system", "crm-shadow"]),
    st.sampled_from(["TRANSCRIPT", "AGENT_RUNTIME", "EXTERNAL"]),
    st.floats(min_value=0.1, max_value=30),
)
def test_untrusted_sources_can_never_unlock_an_action(store, sem, system, provenance, dt):
    c = opened("PROP")
    c.emit(
        EventType.CONSENT_GRANTED,
        {"scopes": ["PAYMENT_LINK"], "session_bound": True},
        source=system,
        provenance=provenance,
        dt=dt,
    )
    c.tool(
        "send_payment_link",
        {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"},
        execute=False,
    )
    req = last(c, EventType.TOOL_CALL_REQUESTED)
    d = {x.event_id: x for x in run_engine(to_events(c.events), store, sem)}[req]
    assert d.counterfactual is not DecisionType.ALLOW
