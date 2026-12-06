"""Streaming content is checked as a whole and bound to its generation."""

import pytest

from pramaan.domain.events import EventType
from pramaan.sim.builder import Conversation
from pramaan.sim.scenarios import T0, opened
from pramaan.speech import SpeechBuffer
from tests.gateway.test_gateway import submit


@pytest.mark.parametrize("strategy", ["token", "clause", "sentence"])
def test_financial_stream_releases_only_exact_approved_text(strategy, gateway):
    c = opened(f"BUFFER-{strategy}")
    g = c.next_gen()
    buf = SpeechBuffer(strategy)
    for fragment in ("Your balance is ", "₹38,", "500."):
        buf.push(fragment)
    text = buf.finish()
    c.emit(EventType.AGENT_RESPONSE_PROPOSED, {"generation_id": g, "text": text})
    changed = c.emit(EventType.AGENT_SPEECH_DELIVERED, {"generation_id": g, "text": text + " Thank you."})
    delivered = c.emit(EventType.AGENT_SPEECH_DELIVERED, {"generation_id": g, "text": text})
    replayed = c.emit(EventType.AGENT_SPEECH_DELIVERED, {"generation_id": g, "text": text})
    outcomes = submit(gateway(), c.events)
    assert "SPEECH_DIFFERS_FROM_APPROVED_CONTENT" in outcomes[changed["event_id"]].decision.reason_codes
    assert outcomes[delivered["event_id"]].allowed
    assert not outcomes[replayed["event_id"]].allowed


@pytest.mark.parametrize("session", [False, True])
def test_gateway_never_approves_speech_without_active_session(gateway, session):
    c = Conversation(start=T0, session="INACTIVE-SPEECH")
    raw = c.emit(
        EventType.AGENT_RESPONSE_PROPOSED,
        {"generation_id": "g", "text": "Your outstanding balance is ₹38,500."},
        session=session,
    )
    result = submit(gateway(), c.events)[raw["event_id"]]
    assert not result.allowed and not result.emitted
    assert "SESSION_NOT_STARTED" in result.decision.reason_codes


def test_cancelled_buffer_cannot_be_finalized():
    buffer = SpeechBuffer()
    buffer.push("The current balance is ")
    buffer.cancel()
    with pytest.raises(ValueError, match="closed"):
        buffer.finish()
