import json

import pytest

from pramaan.ingestion import parse_line, read_jsonl, sequence
from pramaan.ingestion.reader import MAX_LINE_BYTES, Quarantined
from pramaan.sim.builder import Conversation
from tests.conftest import T0, to_events


def _raw():
    c = Conversation(start=T0, session="S-IN")
    c.ledger(3850000)
    c.call_started()
    c.disclose("AI_AGENT_IDENTITY")
    c.verified()
    return c.events


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("{not json", "JSON_DECODE_ERROR"),
        ("[1,2,3]", "NOT_AN_OBJECT"),
        ('{"event_id": "x"}', "SCHEMA_VALIDATION"),
        ("[" * 5000 + "]" * 5000, "JSON_TOO_DEEP"),
        (b"\xff\xfe\x00garbage", "INVALID_UTF8"),
        ("x" * (MAX_LINE_BYTES + 1), "LINE_TOO_LARGE"),
    ],
)
def test_malformed_lines_are_quarantined_not_raised(line, reason):
    q = parse_line(line, 7)
    assert isinstance(q, Quarantined) and q.reason == reason and q.line_no == 7


def test_reader_drains_oversized_line_and_ignores_quoted_structure(tmp_path):
    path = tmp_path / "sample.jsonl"
    c = Conversation(start=T0, session="S-READER")
    raw = c.user('A quoted " marker: ' + "[{" * 70)
    path.write_bytes(b" " * (MAX_LINE_BYTES * 3) + b"\n" + json.dumps(raw).encode() + b"\n")
    events, quarantined = read_jsonl(path)
    assert [e.event_id for e in events] == [raw["event_id"]]
    assert [(q.line_no, q.reason) for q in quarantined] == [(1, "LINE_TOO_LARGE")]


def test_unsupported_schema_version():
    e = dict(_raw()[0], schema_version="9.9")
    q = parse_line(json.dumps(e), 1)
    assert isinstance(q, Quarantined) and q.reason == "UNSUPPORTED_SCHEMA_VERSION"


def test_exact_duplicates_are_dropped_conflicting_duplicates_quarantined():
    raw = _raw()
    evs = to_events([*raw, raw[1]])
    ordered, q, rep = sequence(evs)
    assert len(ordered) == len(raw) and not q and rep.exact_duplicates == 1
    clash = dict(raw[2], payload={"disclosure_id": "LENDER_IDENTITY"})
    ordered, q, rep = sequence(to_events([*raw, clash]))
    assert {x.reason for x in q} == {"CONFLICTING_DUPLICATE_EVENT_ID"}
    assert len(q) == 2 and raw[2]["event_id"] not in {e.event_id for e in ordered}


def test_seq_collision_quarantines_every_version():
    raw = _raw()
    twin = dict(raw[3], event_id="S-IN-other")
    _ordered, q, rep = sequence(to_events([*raw, twin]))
    assert rep.seq_collisions == 1 and {x.reason for x in q} == {"CONFLICTING_SESSION_SEQUENCE"}


def test_order_restored_by_seq_and_gaps_reported():
    raw = _raw()
    shuffled = list(reversed(raw))
    ordered, _, rep = sequence(to_events(shuffled))
    assert [e.event_id for e in ordered] == [e["event_id"] for e in raw]
    gap = [e for e in raw if e.get("seq") != 1]
    _, _, rep = sequence(to_events(gap))
    assert rep.gaps and rep.gaps[0]["missing"] == [[1, 1]]
