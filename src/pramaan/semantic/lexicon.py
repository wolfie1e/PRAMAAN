"""Deterministic phrase-lexicon matcher (semantic layer 1).

Phrases are compiled to skeleton-token sequences and matched as gapped subsequences over the utterance's
skeleton tokens. An inverted index on each phrase's first token keeps matching ~O(tokens).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pramaan.semantic.normalize import plain, skeleton_token, tokens


class LexiconEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    category: str
    speaker: Literal["BORROWER", "AGENT", "ANY"] = "ANY"
    phrases: list[str] = Field(min_length=1, max_length=200)
    max_gap: int = Field(default=2, ge=0, le=4)
    negatable: bool = False
    negated_category: str | None = None
    confidence: float = Field(default=0.9, ge=0, le=1)


class LexiconDoc(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: str
    negators: list[str]
    entries: list[LexiconEntry]


@dataclass(frozen=True, slots=True)
class LexHit:
    category: str
    entry_id: str
    phrase: str
    start: int
    end: int
    negated: bool
    confidence: float


@dataclass(frozen=True, slots=True)
class _Compiled:
    entry: LexiconEntry
    phrase: str
    seq: tuple[str, ...]


class Lexicon:
    def __init__(self, doc: LexiconDoc) -> None:
        self.version = doc.version
        self.entries = tuple(doc.entries)
        self.negators = frozenset(skeleton_token(t) for neg in doc.negators for t in tokens(plain(neg)))
        self._index: dict[str, list[_Compiled]] = {}
        for e in doc.entries:
            for ph in e.phrases:
                seq = tuple(skeleton_token(t) for t in tokens(plain(ph)))
                if not seq:
                    continue
                self._index.setdefault(seq[0], []).append(_Compiled(e, ph, seq))

    @classmethod
    def load(cls, path: Path) -> Lexicon:
        from pramaan.policy.loader import safe_load_yaml

        return cls(LexiconDoc.model_validate(safe_load_yaml(path)))

    @staticmethod
    def _match_at(sks: list[str], i: int, seq: tuple[str, ...], max_gap: int) -> int | None:
        """Return end index (exclusive) if ``seq`` matches starting at token ``i`` with bounded gaps."""
        j = i + 1
        for want in seq[1:]:
            limit = min(len(sks), j + max_gap + 1)
            k = j
            while k < limit and sks[k] != want:
                k += 1
            if k >= limit:
                return None
            j = k + 1
        return j

    def match(self, text: str, speaker: str) -> list[LexHit]:
        sks = [skeleton_token(t) for t in tokens(plain(text))]
        hits: list[LexHit] = []
        seen: set[tuple[str, int]] = set()
        for i, sk in enumerate(sks):
            for comp in self._index.get(sk, ()):
                e = comp.entry
                if e.speaker != "ANY" and e.speaker != speaker:
                    continue
                end = self._match_at(sks, i, comp.seq, e.max_gap)
                if end is None:
                    continue
                negated = False
                if e.negatable:
                    window = sks[max(0, i - 1) : end]
                    negated = any(t in self.negators for t in window if t not in comp.seq)
                category = e.category
                if negated:
                    if e.negated_category is None:
                        continue
                    category = e.negated_category
                key = (category, i)
                if key in seen:
                    continue
                seen.add(key)
                hits.append(LexHit(category, e.id, comp.phrase, i, end, negated, e.confidence))
        return hits
