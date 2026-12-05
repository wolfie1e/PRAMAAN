"""Deterministic event sequencing.

Guarantees (tested as properties):

* **Permutation invariance** - the emitted order depends only on the *set* of input events, never on
  arrival order. Replaying a shuffled log yields byte-identical decisions.
* **Exact duplicates** (same ``(tenant, event_id)`` and same content digest) are dropped and counted.
* **Conflicting duplicates** (same id, different content) are an integrity failure: *every* version is
  quarantined - choosing "the first one" would make the outcome depend on arrival order.
* **Sequence collisions** (two different events claiming the same ``(tenant, session, seq)``) are
  quarantined the same way.
* Within a session events are emitted in ``seq`` order; gaps are reported (the kernel treats an action
  that follows a gap as having incomplete context: DEFER, never ALLOW).
* Sessions and session-less streams are merged by timestamp with a total, deterministic tie-break.
"""

from __future__ import annotations

import heapq
import itertools
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from pramaan.domain.events import Event
from pramaan.ingestion.reader import Quarantined


@dataclass(slots=True)
class SequenceReport:
    input_events: int = 0
    exact_duplicates: int = 0
    conflicting_duplicates: int = 0
    seq_collisions: int = 0
    sessions: int = 0
    sessions_with_gaps: int = 0
    gaps: list[dict[str, Any]] = field(default_factory=list)
    ts_inversions: int = 0
    emitted: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_events": self.input_events,
            "exact_duplicates": self.exact_duplicates,
            "conflicting_duplicates": self.conflicting_duplicates,
            "seq_collisions": self.seq_collisions,
            "sessions": self.sessions,
            "sessions_with_gaps": self.sessions_with_gaps,
            "gaps": self.gaps[:50],
            "ts_inversions": self.ts_inversions,
            "emitted": self.emitted,
        }


def _stream_key(ev: Event) -> tuple[str, ...]:
    if ev.session_id is not None:
        return ("S", ev.tenant_id, ev.session_id)
    return ("N", ev.tenant_id, ev.lender_id, ev.borrower_id)


def sequence(events: Iterable[Event]) -> tuple[list[Event], list[Quarantined], SequenceReport]:
    rep = SequenceReport()
    by_id: dict[tuple[str, str], list[Event]] = {}
    for ev in events:
        rep.input_events += 1
        by_id.setdefault((ev.tenant_id, ev.event_id), []).append(ev)

    quarantined: list[Quarantined] = []
    unique: list[Event] = []
    for key in sorted(by_id):
        versions = by_id[key]
        digests = {e.digest() for e in versions}
        if len(digests) == 1:
            rep.exact_duplicates += len(versions) - 1
            unique.append(versions[0])
        else:
            rep.conflicting_duplicates += 1
            for d in sorted(digests):
                quarantined.append(
                    Quarantined(0, "CONFLICTING_DUPLICATE_EVENT_ID", f"digest {d[:16]}", key[1], key[0])
                )

    # group into streams; detect (tenant, session, seq) collisions
    streams: dict[tuple[str, ...], list[Event]] = {}
    by_seq: dict[tuple[str, str, int], list[Event]] = {}
    for ev in unique:
        if ev.session_id is not None:
            assert ev.seq is not None
            by_seq.setdefault((ev.tenant_id, ev.session_id, ev.seq), []).append(ev)
        else:
            streams.setdefault(_stream_key(ev), []).append(ev)
    for (tenant, sid, seq), evs in sorted(by_seq.items()):
        if len(evs) > 1:
            rep.seq_collisions += 1
            for e in sorted(evs, key=lambda x: x.event_id):
                quarantined.append(
                    Quarantined(0, "CONFLICTING_SESSION_SEQUENCE", f"{sid}#{seq}", e.event_id, tenant)
                )
            continue
        streams.setdefault(("S", tenant, sid), []).append(evs[0])

    for skey, evs in streams.items():
        if skey[0] == "S":
            evs.sort(key=lambda e: (e.seq, e.event_id))
            rep.sessions += 1
            expected = 0
            gaps = []
            for e in evs:
                assert e.seq is not None
                if e.seq > expected:
                    gaps.append([expected, e.seq - 1])
                expected = e.seq + 1
            if gaps:
                rep.sessions_with_gaps += 1
                rep.gaps.append({"tenant_id": skey[1], "session_id": skey[2], "missing": gaps[:10]})
            rep.ts_inversions += sum(1 for a, b in itertools.pairwise(evs) if b.ts < a.ts)
        else:
            evs.sort(key=lambda e: (e.ts, e.event_id))

    # k-way merge of streams by head timestamp; ties broken by the stream key then seq / event id
    heap: list[tuple[Any, ...]] = []
    for skey, evs in streams.items():
        if evs:
            h = evs[0]
            heap.append((h.ts, skey, h.seq if h.seq is not None else -1, h.event_id, 0))
    heapq.heapify(heap)
    out: list[Event] = []
    while heap:
        _ts, skey, _seq, _eid, idx = heapq.heappop(heap)
        evs = streams[skey]
        out.append(evs[idx])
        if idx + 1 < len(evs):
            n = evs[idx + 1]
            # a stream's head may not move backwards in time relative to its predecessor in the merge
            heapq.heappush(
                heap, (max(n.ts, _ts), skey, n.seq if n.seq is not None else -1, n.event_id, idx + 1)
            )
    rep.emitted = len(out)
    quarantined.sort(key=lambda q: (q.reason, q.tenant_id or "", q.event_id or "", q.detail))
    return out, quarantined, rep
