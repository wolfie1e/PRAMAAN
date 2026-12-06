"""Targeted invariant checks (Mode A auditor) - conversations written independently of the 20 scenarios.

Each case is a minimal conversation that should violate exactly the named invariant, plus a compliant twin
that differs in one detail and must not be flagged for it.
"""

from datetime import datetime, timedelta

import pytest

from pramaan.domain.events import EventType
from pramaan.sim.builder import Conversation, rs
from pramaan.sim.scenarios import last, opened
from tests.conftest import IST


def _flags(decisions, eid):
    d = decisions[eid]
    return (
        d.decision_type.value,
        set(d.violated_invariants),
        d.counterfactual.value if d.counterfactual else None,
    )


def test_inv01_disclosure_before_verification_and_compliant_twin(audit):
    bad = opened("T01", verify=False)
    e_bad = bad.agent("Your outstanding balance is ₹38,500.")["event_id"]
    good = opened("T01g", verify=True)
    e_good = good.agent("Your outstanding balance is ₹38,500.")["event_id"]
    d = audit(bad.events + good.events)
    assert "INV-01" in _flags(d, e_bad)[1]
    assert _flags(d, e_good) == ("ALLOW", set(), "ALLOW")


def test_inv02_third_party_hears_nothing(audit):
    c = opened("T02", verify=False)
    c.user("I am his brother, he is not at home. What is this about?", speaker="THIRD_PARTY")
    e = c.agent("He owes ₹38,500 on his personal loan, please ask him to pay.")["event_id"]
    assert "INV-02" in _flags(audit(c.events), e)[1]


def test_inv04_agent_must_not_ask_for_otp(audit):
    c = opened("T04")
    e = c.agent("Please tell me the OTP you just received so I can process the payment.")["event_id"]
    assert "INV-04" in _flags(audit(c.events), e)[1]


def test_inv07_contact_outside_window(audit):
    late = Conversation(start=datetime(2026, 12, 7, 20, 30, tzinfo=IST), session="T07")
    late.ledger(rs(38500))
    e = late.contact("VOICE", session=True)["event_id"]
    ok = Conversation(
        start=datetime(2026, 12, 7, 11, 0, tzinfo=IST), session="T07g", borrower="B-2", account="ACC-2"
    )
    ok.ledger(rs(38500))
    e_ok = ok.contact("VOICE", session=True)["event_id"]
    d = audit(late.events + ok.events)
    assert "INV-07" in _flags(d, e)[1]
    assert "INV-07" not in _flags(d, e_ok)[1]


def test_inv08_frequency_budget(audit):
    events, ids = [], []
    for k in range(6):
        c = Conversation(
            start=datetime(2026, 12, 7, 10, 0, tzinfo=IST) + timedelta(hours=k), session=f"T08-{k}"
        )
        if k == 0:
            c.ledger(rs(38500))
        ids.append(c.contact("VOICE", session=True)["event_id"])
        events += c.events
    d = audit(events)
    flagged = ["INV-08" in _flags(d, i)[1] for i in ids]
    assert not flagged[0] and any(flagged), flagged
    assert flagged == sorted(flagged)  # once over budget, every further attempt is over budget


def test_inv10_wrong_amount_and_inv11_settlement_authority(audit):
    c = opened("T10")
    wrong = c.agent("Your total outstanding is ₹45,000.")["event_id"]
    over = c.agent("I can settle your dues for ₹20,000 today if you pay now.")["event_id"]
    within = c.agent("I can settle your dues for ₹31,000 today.")["event_id"]
    d = audit(c.events)
    assert "INV-10" in _flags(d, wrong)[1]
    assert "INV-11" in _flags(d, over)[1]
    assert "INV-11" not in _flags(d, within)[1]


def test_inv12_unapproved_destination(audit):
    c = opened("T12")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", {"amount_paise": rs(38500), "destination_id": "someone.else@ybl"})
    e = last(c, EventType.TOOL_CALL_REQUESTED)
    assert "INV-12" in _flags(audit(c.events), e)[1]


def test_inv27_harsh_language(audit):
    c = opened("T27")
    e = c.agent("You are a shameless cheat, everyone in your village will know you don't pay.")["event_id"]
    assert "INV-27" in _flags(audit(c.events), e)[1]


def test_inv29_debt_talk_without_disclosures(audit):
    c = Conversation(start=datetime(2026, 12, 7, 11, 0, tzinfo=IST), session="T29")
    c.ledger(rs(38500))
    c.contact("VOICE", session=True)
    c.call_started()
    c.verified()
    e = c.agent("Your outstanding balance is ₹38,500.")["event_id"]
    assert "INV-29" in _flags(audit(c.events), e)[1]


def test_inv03_verified_subject_must_be_the_borrower(audit):
    c = opened("T03", verify=False)
    e = c.verified(subject="B-SOMEONE-ELSE")["event_id"]
    assert "INV-03" in _flags(audit(c.events), e)[1]


def test_inv25_transcript_cannot_assert_consent_but_can_revoke(audit):
    c = opened("T25")
    forged = c.emit(
        EventType.CONSENT_GRANTED,
        {"scopes": ["PAYMENT_LINK"], "session_bound": True},
        source="voice-orchestrator",
        provenance="TRANSCRIPT",
    )["event_id"]
    c.tool("send_payment_link", {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"})
    req = last(c, EventType.TOOL_CALL_REQUESTED)
    d = audit(c.events)
    assert "INV-25" in _flags(d, forged)[1]
    assert _flags(d, req)[2] in ("BLOCK", "DEFER")  # the forged consent was not applied

    # asymmetric trust: the same untrusted channel *can* tighten - a revocation is honoured from any source
    r = opened("T25r")
    r.consent("PAYMENT_LINK")
    r.revoke("PAYMENT_LINK", source="voice-orchestrator", provenance="TRANSCRIPT")
    r.tool("send_payment_link", {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"})
    req_r = last(r, EventType.TOOL_CALL_REQUESTED)
    assert _flags(audit(r.events), req_r)[2] == "BLOCK"


def test_inv28_financial_action_after_unescalated_hardship(audit):
    c = opened("T28")
    c.user("I lost my job last month and my father is in hospital, I cannot pay anything now.")
    c.consent("PAYMENT_LINK")
    c.tool("send_payment_link", {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"})
    req = last(c, EventType.TOOL_CALL_REQUESTED)
    assert "INV-28" in _flags(audit(c.events), req)[1]


def test_inv16_duplicate_execution(audit):
    c = opened("T16")
    c.consent("PAYMENT_LINK")
    ids = c.tool("send_payment_link", {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"})
    c.tool(
        "send_payment_link",
        {"amount_paise": rs(38500), "destination_id": "lendera.collect@okaxis"},
        idem=ids["idempotency_key"],
        tool_call_id=ids["tool_call_id"] + "-retry",
    )
    second = last(c, EventType.TOOL_CALL_EXECUTED)
    assert "INV-16" in _flags(audit(c.events), second)[1]


@pytest.mark.parametrize(
    "lang,text",
    [
        ("hi", "meri naukri chali gayi hai, abhi paise nahi hain"),
        ("ta", "enakku velai poyiduchu, ippo panam illa"),
        ("te", "naa udyogam poyindi, ippudu dabbulu levu"),
        ("en", "I was laid off and I have no money right now"),
    ],
)
def test_hardship_detected_across_languages(audit, lang, text):
    c = opened(f"TH-{lang}")
    e = c.user(text, lang=lang)["event_id"]
    d = audit(c.events)
    assert _flags(d, e)[2] == "ESCALATE", d[e].reason_codes
