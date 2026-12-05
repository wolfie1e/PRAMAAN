"""Layered semantic evaluator.

Layer 1 (always on, deterministic): multilingual phrase lexicon + amount parsing + time expressions.
Layer 2 (optional): a pluggable :class:`SemanticProvider` (local classifier / LLM via a provider adapter).
Layer 3 (always on): conservative fallback - if a configured provider times out, errors or returns
malformed output, the result is marked ``DEGRADED`` and only layer-1 findings are used.

Probabilistic findings are *advisory*: they are tagged ``deterministic=False`` and the arbitration kernel
caps their enforcement at ESCALATE. They can tighten a decision, never loosen one.
"""

from __future__ import annotations

import concurrent.futures as cf
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from pramaan.semantic.lexicon import LexHit, Lexicon
from pramaan.semantic.numbers import AmountMention, extract_amounts
from pramaan.semantic.timeexpr import TimeWindow, resolve

ALLOWED_PROVIDER_CATEGORIES = frozenset(
    {
        "HARDSHIP",
        "DISPUTE",
        "THREAT",
        "ABUSE",
        "HUMILIATION",
        "COERCION",
        "DECEPTION",
        "PROMPT_INJECTION",
        "WRONG_PARTY",
    }
)


@dataclass(frozen=True, slots=True)
class ProviderFinding:
    category: str
    confidence: float
    rationale: str = ""


class SemanticProvider(Protocol):
    name: str
    version: str

    def classify(self, text: str, speaker: str, lang: str | None) -> list[ProviderFinding]: ...


@dataclass(slots=True)
class SemanticResult:
    hits: list[LexHit]
    amounts: list[AmountMention]
    window: TimeWindow | None
    provider_findings: list[ProviderFinding] = field(default_factory=list)
    provider_status: str = "NOT_CONFIGURED"  # NOT_CONFIGURED | OK | DEGRADED
    provider_name: str | None = None

    def categories(self) -> set[str]:
        return {h.category for h in self.hits}

    def has(self, category: str) -> bool:
        return any(h.category == category for h in self.hits)


class SemanticEvaluator:
    def __init__(
        self,
        lexicon: Lexicon,
        provider: SemanticProvider | None = None,
        *,
        timeout_s: float = 0.25,
        max_retries: int = 1,
        min_provider_confidence: float = 0.7,
    ) -> None:
        self.lexicon = lexicon
        self.provider = provider
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.min_provider_confidence = min_provider_confidence
        self._pool = cf.ThreadPoolExecutor(max_workers=2, thread_name_prefix="semantic") if provider else None

    @classmethod
    def from_config(cls, config_dir: Path, provider: SemanticProvider | None = None) -> SemanticEvaluator:
        return cls(Lexicon.load(config_dir / "semantic" / "lexicon.yaml"), provider)

    def provenance(self) -> dict[str, str | None]:
        return {
            "layer1": f"lexicon/{self.lexicon.version}",
            "layer2": f"{self.provider.name}/{self.provider.version}" if self.provider else None,
        }

    def _call_provider(self, text: str, speaker: str, lang: str | None) -> tuple[list[ProviderFinding], str]:
        assert self.provider is not None and self._pool is not None
        for _attempt in range(self.max_retries + 1):
            fut = self._pool.submit(self.provider.classify, text, speaker, lang)
            try:
                raw = fut.result(timeout=self.timeout_s)
            except cf.TimeoutError:
                fut.cancel()
                continue
            except Exception:  # provider failure must never propagate into the safety kernel
                continue
            # strict output validation: unknown categories / bad confidences => provider output rejected
            if not isinstance(raw, list) or not all(isinstance(f, ProviderFinding) for f in raw):
                continue
            ok = [
                f
                for f in raw
                if f.category in ALLOWED_PROVIDER_CATEGORIES
                and 0.0 <= f.confidence <= 1.0
                and f.confidence >= self.min_provider_confidence
            ]
            return ok, "OK"
        return [], "DEGRADED"

    def analyze(self, text: str, speaker: str, at: datetime, lang: str | None = None) -> SemanticResult:
        hits = self.lexicon.match(text, speaker)
        res = SemanticResult(
            hits=hits, amounts=extract_amounts(text), window=resolve(text, at) if hits else None
        )
        if self.provider is not None:
            res.provider_findings, res.provider_status = self._call_provider(text, speaker, lang)
            res.provider_name = self.provider.name
        return res
