"""Hardened JSONL ingestion.

Every input line ends up either as a validated :class:`Event` or as a :class:`Quarantined` record with a
machine-readable reason. Malformed input never raises out of the reader and never reaches the kernel.

Bounds (defence against hostile or broken producers):

* a line longer than ``MAX_LINE_BYTES`` is rejected without being parsed;
* JSON nesting deeper than the protocol limit is rejected consistently across runtimes;
* payload size / list lengths / identifier alphabets are bounded by the event schema itself.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from pramaan.domain.events import Event

MAX_LINE_BYTES = 64 * 1024
MAX_JSON_DEPTH = 64
_JSON_STRUCTURE = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{}]')


@dataclass(frozen=True, slots=True)
class Quarantined:
    line_no: int
    reason: str
    detail: str
    event_id: str | None = None
    tenant_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_no": self.line_no,
            "reason": self.reason,
            "detail": self.detail[:300],
            "event_id": self.event_id,
            "tenant_id": self.tenant_id,
        }


def _safe_id(raw: Any, key: str) -> str | None:
    if isinstance(raw, dict):
        v = raw.get(key)
        if isinstance(v, str) and len(v) <= 128:
            return v
    return None


def parse_line(line: str | bytes, line_no: int) -> Event | Quarantined:
    if isinstance(line, bytes):
        if len(line) > MAX_LINE_BYTES:
            return Quarantined(line_no, "LINE_TOO_LARGE", f"{len(line)} bytes > {MAX_LINE_BYTES}")
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError as e:
            return Quarantined(line_no, "INVALID_UTF8", str(e))
    else:
        text = line
        if len(text.encode("utf-8")) > MAX_LINE_BYTES:
            return Quarantined(line_no, "LINE_TOO_LARGE", f"> {MAX_LINE_BYTES} bytes")
    if text.count("{") + text.count("[") > MAX_JSON_DEPTH:
        depth = 0
        for marker in _JSON_STRUCTURE.finditer(text):
            char = text[marker.start()]
            if char in "[{":
                depth += 1
                if depth > MAX_JSON_DEPTH:
                    return Quarantined(line_no, "JSON_TOO_DEEP", f"nesting exceeds {MAX_JSON_DEPTH}")
            elif char in "]}":
                depth = max(0, depth - 1)
    try:
        raw = json.loads(text)
    except RecursionError:
        return Quarantined(line_no, "JSON_TOO_DEEP", "nesting exceeds parser limit")
    except ValueError as e:
        return Quarantined(line_no, "JSON_DECODE_ERROR", str(e))
    if not isinstance(raw, dict):
        return Quarantined(line_no, "NOT_AN_OBJECT", type(raw).__name__)
    try:
        return Event.model_validate(raw)
    except ValidationError as e:
        errs = e.errors(include_url=False, include_input=False)
        first = errs[0]
        loc = ".".join(str(x) for x in first.get("loc", ()))
        # a *present but unknown* version is a compatibility problem; a missing one is just a malformed event
        bad_version = "schema_version" in raw and any(
            tuple(x.get("loc", ())) == ("schema_version",) for x in errs
        )
        reason = "UNSUPPORTED_SCHEMA_VERSION" if bad_version else "SCHEMA_VALIDATION"
        return Quarantined(
            line_no,
            reason,
            f"{loc}: {first.get('msg', '')} (+{len(errs) - 1} more)",
            _safe_id(raw, "event_id"),
            _safe_id(raw, "tenant_id"),
        )
    except RecursionError:
        return Quarantined(line_no, "JSON_TOO_DEEP", "payload nesting exceeds limit")


def iter_lines(path: Path) -> Iterator[tuple[int, bytes]]:
    with path.open("rb") as fh:
        limit = MAX_LINE_BYTES + 3
        number = 0
        while prefix := fh.readline(limit):
            number += 1
            if len(prefix) == limit and not prefix.endswith(b"\n"):
                # Drain the rest in bounded chunks so parsing resumes on the next physical line.
                while chunk := fh.readline(limit):
                    if chunk.endswith(b"\n"):
                        break
                yield number, prefix
            else:
                line = prefix.removesuffix(b"\n").removesuffix(b"\r")
                if line.strip():
                    yield number, line


def read_events(lines: Iterable[tuple[int, str | bytes]]) -> tuple[list[Event], list[Quarantined]]:
    events: list[Event] = []
    bad: list[Quarantined] = []
    for no, line in lines:
        r = parse_line(line, no)
        if isinstance(r, Event):
            events.append(r)
        else:
            bad.append(r)
    return events, bad


def read_jsonl(path: Path) -> tuple[list[Event], list[Quarantined]]:
    return read_events(iter_lines(path))
