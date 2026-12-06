"""Offset indexes for the local workspace's audit records and source evidence."""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, BinaryIO

from pramaan.audit.certificate import check_all
from pramaan.ingestion.reader import MAX_LINE_BYTES, Quarantined, parse_line

SUMMARY_FIELDS = (
    "decision_id",
    "event_id",
    "event_type",
    "tenant_id",
    "lender_id",
    "borrower_id",
    "session_id",
    "event_ts",
    "decision_type",
    "severity",
    "counterfactual",
    "violated_invariants",
    "reason_codes",
)
Scope = tuple[str, str, str]
Key = tuple[Scope, str]


def _scope(row: dict[str, Any]) -> Scope:
    return row["tenant_id"], row["lender_id"], row["borrower_id"]


def _read_at(file: BinaryIO, position: int) -> dict[str, Any]:
    file.seek(position)
    return json.loads(file.readline())


@dataclass(frozen=True, slots=True)
class Entry:
    offset: int
    row: dict[str, Any]
    search: str


class AuditIndex:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: list[Entry] = []
        self.decisions: dict[str, Entry] = {}
        self.sessions: dict[Key, list[Entry]] = defaultdict(list)
        self.tenants: set[str] = set()
        self.events: dict[Key, str] = {}
        with path.open("rb") as file:
            while line := file.readline():
                if not line.strip():
                    continue
                record = json.loads(line)
                decision = record["body"]["decision"]
                row = {key: decision.get(key) for key in SUMMARY_FIELDS}
                row["record_index"] = record["i"]
                search = " ".join(str(value) for value in row.values()).replace("_", " ").casefold()
                entry = Entry(file.tell() - len(line), row, search)
                self.entries.append(entry)
                self.tenants.add(row["tenant_id"])
                self.decisions[row["decision_id"]] = entry
                self.events[(_scope(row), row["event_id"])] = row["decision_id"]
                if row["session_id"]:
                    self.sessions[(_scope(row), row["session_id"])].append(entry)

    def search(
        self,
        *,
        query: str,
        severity: str,
        outcome: str,
        tenant: str,
        invariant: str,
        flagged: bool,
        offset: int,
        limit: int,
    ) -> dict[str, Any]:
        words = query.casefold().replace("_", " ").split()
        rows = []
        for entry in reversed(self.entries):
            row = entry.row
            if (
                (not flagged or row["decision_type"] == "FLAG_FOR_AUDIT")
                and (not severity or row["severity"] == severity)
                and (not outcome or (row["counterfactual"] or row["decision_type"]) == outcome)
                and (not tenant or row["tenant_id"] == tenant)
                and (not invariant or invariant in (row["violated_invariants"] or ()))
                and all(word in entry.search for word in words)
            ):
                rows.append(row)
        return {
            "items": rows[offset : offset + limit],
            "matched": len(rows),
            "total": len(self.entries),
            "tenants": sorted(self.tenants),
            "offset": offset,
            "limit": limit,
        }

    def detail(self, decision_id: str) -> dict[str, Any] | None:
        entry = self.decisions.get(decision_id)
        if entry is None:
            return None
        with self.path.open("rb") as file:
            record = _read_at(file, entry.offset)
        decision = record["body"]["decision"]
        if decision["decision_id"] != decision_id:
            raise ValueError("audit changed while a decision was being read")
        same_session = self.sessions.get((_scope(entry.row), entry.row["session_id"]), [])
        position = next((i for i, other in enumerate(same_session) if other is entry), 0)
        # Keep the selected decision in view even for exceptionally long sessions.
        start = max(0, min(position - 50, len(same_session) - 100))
        return {
            "decision": decision,
            "record": {key: record[key] for key in ("i", "hash", "prev")},
            "certificate": check_all([decision]),
            "related": [item.row for item in same_session[start : start + 100]],
            "session_decisions": len(same_session),
        }


class SourceIndex:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.events: dict[Key, int | None] = {}
        self.sessions: dict[Key, list[int]] = defaultdict(list)
        digest = hashlib.sha256()
        with path.open("rb") as file:
            offset = 0
            while chunk := file.readline(MAX_LINE_BYTES + 3):
                digest.update(chunk)
                raw = None
                if len(chunk) <= MAX_LINE_BYTES + 2 and not chunk.isspace():
                    with contextlib.suppress(ValueError, RecursionError):
                        raw = json.loads(chunk)
                elif not chunk.endswith(b"\n"):
                    while rest := file.readline(MAX_LINE_BYTES + 3):
                        digest.update(rest)
                        if rest.endswith(b"\n"):
                            break
                if isinstance(raw, dict) and all(
                    isinstance(raw.get(key), str)
                    for key in ("tenant_id", "lender_id", "borrower_id", "event_id")
                ):
                    scope = _scope(raw)
                    key = (scope, raw["event_id"])
                    # Duplicate source identifiers are ambiguous until a replay resolves them.
                    self.events[key] = offset if key not in self.events else None
                    if isinstance(raw.get("session_id"), str):
                        self.sessions[(scope, raw["session_id"])].append(offset)
                offset = file.tell()
        self.sha256 = digest.hexdigest()

    def timeline(self, decision: dict[str, Any], audit: AuditIndex) -> dict[str, Any]:
        scope = _scope(decision)
        cited = set(decision["evidence_references"])
        cited.add(decision["event_id"])
        selected = self.events.get((scope, decision["event_id"]))
        related = self.sessions.get((scope, decision["session_id"]), [])
        center = next((i for i, offset in enumerate(related) if offset == selected), 0)
        start = max(0, min(center - 55, len(related) - 110))
        offsets = set(related[start : start + 110])
        offsets.update(pos for reference in cited if (pos := self.events.get((scope, reference))) is not None)
        records = []
        with self.path.open("rb") as file:
            for offset in sorted(offsets):
                file.seek(offset)
                event = parse_line(file.readline(MAX_LINE_BYTES + 3).rstrip(b"\r\n"), 1)
                if isinstance(event, Quarantined):
                    continue
                event_key = (scope, event.event_id)
                if event.borrower_key != scope or self.events.get(event_key) != offset:
                    continue
                records.append(
                    {
                        "event_id": event.event_id,
                        "event_type": event.type.value,
                        "at": event.ts.isoformat(),
                        "sequence": event.seq,
                        "actor": event.actor.type.value,
                        "source": event.source.system,
                        "payload": event.payload,
                        "cited": event.event_id in cited,
                        "decision_id": audit.events.get(event_key),
                    }
                )
        return {
            "status": "matched",
            "session_events": len(related),
            "items": records,
            "unresolved": sorted(cited - {item["event_id"] for item in records}),
        }


@lru_cache(maxsize=2)
def _audit(path: Path, modified: int, size: int) -> AuditIndex:
    return AuditIndex(path)


@lru_cache(maxsize=2)
def _source(path: Path, modified: int, size: int) -> SourceIndex:
    return SourceIndex(path)


def audit_index(path: Path) -> AuditIndex:
    stat = path.stat()
    return _audit(path, stat.st_mtime_ns, stat.st_size)


def source_timeline(
    path: Path, expected_digest: str | None, decision: dict[str, Any], audit: AuditIndex
) -> dict[str, Any]:
    if not expected_digest:
        return {"status": "unrecorded"}
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {"status": "missing"}
    source = _source(path, stat.st_mtime_ns, stat.st_size)
    if source.sha256 != expected_digest:
        return {"status": "mismatch"}
    result = source.timeline(decision, audit)
    if path.stat().st_mtime_ns != stat.st_mtime_ns or path.stat().st_size != stat.st_size:
        return {"status": "mismatch"}
    return result
