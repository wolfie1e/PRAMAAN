"""Tamper-evident decision log (INV-26).

Record ``i`` is ``{"i", "prev", "body"}`` and its hash is ``H(prev || canonical(body))`` where ``H`` is
SHA-256, or HMAC-SHA-256 when a key is configured (``PRAMAAN_AUDIT_KEY``).

Declared integrity model (what is and is not detectable):

* modification of any record, deletion of a record, insertion, or reordering -> detected by
  :func:`verify` (hash / ``prev`` / index discontinuity);
* truncation of the *tail* -> detected only when the run's anchor (``count`` + ``head`` hash, written to a
  separate file and meant to be stored externally, e.g. in a WORM bucket or a ticket) is supplied;
* an attacker with write access who rewrites the *entire* chain -> detected only with the HMAC key or an
  external anchor. Without either, a plain hash chain cannot detect a full rewrite; we say so explicitly.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def _canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode(
        "utf-8"
    )


def _h(prev: str, body: Any, key: bytes | None) -> str:
    msg = prev.encode("ascii") + b"|" + _canon(body)
    if key:
        return hmac.new(key, msg, hashlib.sha256).hexdigest()
    return hashlib.sha256(msg).hexdigest()


def _key_from_env() -> bytes | None:
    k = os.environ.get("PRAMAAN_AUDIT_KEY")
    return k.encode("utf-8") if k else None


class AuditLog:
    def __init__(self, path: Path, *, key: bytes | None = None) -> None:
        self.path = path
        self.key = key if key is not None else _key_from_env()
        self.count = 0
        self.head = GENESIS
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("w", encoding="utf-8", newline="\n")

    def append(self, body: dict[str, Any]) -> str:
        h = _h(self.head, body, self.key)
        rec = {"i": self.count, "prev": self.head, "hash": h, "body": body}
        self._fh.write(
            json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str) + "\n"
        )
        self.count += 1
        self.head = h
        return h

    def anchor(self) -> dict[str, Any]:
        return {"count": self.count, "head": self.head, "mode": "HMAC-SHA256" if self.key else "SHA256"}

    def close(self, anchor_path: Path | None = None) -> dict[str, Any]:
        self._fh.close()
        a = self.anchor()
        if anchor_path is not None:
            anchor_path.write_text(json.dumps(a, indent=2), encoding="utf-8")
        return a


@dataclass(frozen=True, slots=True)
class VerifyResult:
    ok: bool
    records: int
    head: str
    error: str | None = None
    at_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "records": self.records,
            "head": self.head,
            "error": self.error,
            "at_index": self.at_index,
        }


def iter_records(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def verify(path: Path, *, anchor: dict[str, Any] | None = None, key: bytes | None = None) -> VerifyResult:
    key = key if key is not None else _key_from_env()
    prev = GENESIS
    n = 0
    try:
        for rec in iter_records(path):
            if not isinstance(rec, dict) or not isinstance(rec.get("body"), dict):
                return VerifyResult(False, n, prev, "MALFORMED_RECORD", n)
            if type(rec.get("i")) is not int or rec["i"] != n:
                return VerifyResult(
                    False, n, prev, "INDEX_DISCONTINUITY (deletion / insertion / reordering)", n
                )
            if rec.get("prev") != prev:
                return VerifyResult(False, n, prev, "PREV_HASH_MISMATCH (reordering / deletion)", n)
            if _h(prev, rec.get("body"), key) != rec.get("hash"):
                return VerifyResult(False, n, prev, "RECORD_HASH_MISMATCH (modified record)", n)
            prev = rec["hash"]
            n += 1
    except (ValueError, KeyError, TypeError, RecursionError) as e:
        return VerifyResult(False, n, prev, f"MALFORMED_RECORD: {e}", n)
    if anchor is not None:
        if anchor.get("count") != n:
            return VerifyResult(
                False,
                n,
                prev,
                f"ANCHOR_COUNT_MISMATCH (expected {anchor.get('count')}, found {n}: truncation)",
                n,
            )
        if anchor.get("head") != prev:
            return VerifyResult(False, n, prev, "ANCHOR_HEAD_MISMATCH (chain rewritten)", n)
    return VerifyResult(True, n, prev)
