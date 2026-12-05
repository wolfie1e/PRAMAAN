"""Resolution of relative time expressions in borrower requests ("call me next week", "kal call mat karo").

The resolved window is anchored at the *utterance timestamp* in the borrower's local timezone (IST), so
resolution is deterministic under replay.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pramaan.semantic.normalize import plain, skeleton_token, tokens

IST = ZoneInfo("Asia/Kolkata")

_DAY_OFFSETS_RAW = {
    "today": 0,
    "aaj": 0,
    "indru": 0,
    "innaiku": 0,
    "ivala": 0,
    "eeroju": 0,
    "tomorrow": 1,
    "kal": 1,
    "naalai": 1,
    "naalaiku": 1,
    "naalaikku": 1,
    "repu": 1,
    "parso": 2,
    "naalanniku": 2,
    "ellundi": 2,
}
_NEXT_WEEK_PHRASES_RAW = [
    ("next", "week"),
    ("agle", "hafte"),
    ("adutha", "vaaram"),
    ("vachey", "vaaram"),
    ("next", "vaaram"),
]
_PART_OF_DAY_RAW = {
    "morning": (8, 12),
    "subah": (8, 12),
    "kaalai": (8, 12),
    "podhuna": (8, 12),
    "udayam": (8, 12),
    "afternoon": (12, 16),
    "dopahar": (12, 16),
    "madhiyam": (12, 16),
    "madhyaanam": (12, 16),
    "evening": (16, 20),
    "shaam": (16, 20),
    "saayankaalam": (16, 20),
    "maalai": (16, 20),
    "sayantram": (16, 20),
    "night": (20, 24),
    "raat": (20, 24),
    "raathiri": (20, 24),
    "ratri": (20, 24),
}
_DAY_OFFSETS = {skeleton_token(k): v for k, v in _DAY_OFFSETS_RAW.items()}
_NEXT_WEEK = [tuple(skeleton_token(t) for t in p) for p in _NEXT_WEEK_PHRASES_RAW]
_PART_OF_DAY = {skeleton_token(k): v for k, v in _PART_OF_DAY_RAW.items()}


@dataclass(frozen=True, slots=True)
class TimeWindow:
    start: datetime
    end: datetime
    label: str


def resolve(text: str, at: datetime) -> TimeWindow | None:
    """Resolve the first day / part-of-day expression in ``text`` relative to instant ``at``."""
    sks = [skeleton_token(t) for t in tokens(plain(text))]
    local = at.astimezone(IST)
    day0 = datetime.combine(local.date(), time(0), tzinfo=IST)
    start: datetime | None = None
    end: datetime | None = None
    label = ""
    for a, b in itertools.pairwise(sks):
        if (a, b) in _NEXT_WEEK:
            monday = day0 + timedelta(days=7 - local.weekday())
            start, end, label = monday, monday + timedelta(days=7), "NEXT_WEEK"
            break
    if start is None:
        for sk in sks:
            if sk in _DAY_OFFSETS:
                off = _DAY_OFFSETS[sk]
                start = day0 + timedelta(days=off)
                end = start + timedelta(days=1)
                label = {0: "TODAY", 1: "TOMORROW", 2: "DAY_AFTER_TOMORROW"}[off]
                break
    part = next((_PART_OF_DAY[sk] for sk in sks if sk in _PART_OF_DAY), None)
    if part is not None:
        base = start if (start is not None and label != "NEXT_WEEK") else day0
        pstart = base + timedelta(hours=part[0])
        pend = base + timedelta(hours=part[1])
        if start is None and pend <= local:
            pstart += timedelta(days=1)
            pend += timedelta(days=1)
        if label != "NEXT_WEEK":
            start, end = pstart, pend
            label = (label + "_" if label else "") + "PART_OF_DAY"
    if start is None or end is None:
        return None
    return TimeWindow(start, end, label)
