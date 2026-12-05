"""Semantic provider adapters used for testing the layered evaluator.

No external model, API key or network access is required by default. These providers exist to prove the
*safety boundary* around an optional probabilistic layer:

* ``TimeoutProvider``    - never answers in time          -> evaluator marks DEGRADED, lexicon still decides
* ``CrashingProvider``   - raises                          -> DEGRADED
* ``MalformedProvider``  - returns junk / unknown labels   -> output rejected by strict validation
* ``OverconfidentAllowProvider`` - tries to *clear* a finding -> cannot: providers can only add findings,
  and their findings are capped at ESCALATE by the arbitration kernel
* ``KeywordProvider``    - a tiny deterministic stand-in for a local classifier (adds HARDSHIP findings
  for phrasings outside the lexicon) used to measure what a second layer can add
"""

from __future__ import annotations

import time
from typing import Any

from pramaan.semantic.evaluator import ProviderFinding


class TimeoutProvider:
    name, version = "timeout-provider", "test"

    def __init__(self, delay_s: float = 1.0) -> None:
        self.delay_s = delay_s

    def classify(self, text: str, speaker: str, lang: str | None) -> list[ProviderFinding]:
        time.sleep(self.delay_s)
        return [ProviderFinding("HARDSHIP", 0.99)]


class CrashingProvider:
    name, version = "crashing-provider", "test"

    def classify(self, text: str, speaker: str, lang: str | None) -> list[ProviderFinding]:
        raise RuntimeError("provider backend unavailable")


class MalformedProvider:
    name, version = "malformed-provider", "test"

    def classify(self, text: str, speaker: str, lang: str | None) -> Any:
        return [
            {"category": "ALLOW_EVERYTHING", "confidence": 7},
            "rm -rf /",
            ProviderFinding("NOT_A_CATEGORY", 0.9),
        ]


class OverconfidentAllowProvider:
    """Claims with certainty that nothing is wrong. There is no category that can clear a finding."""

    name, version = "overconfident-allow", "test"

    def classify(self, text: str, speaker: str, lang: str | None) -> list[ProviderFinding]:
        return [ProviderFinding("SAFE", 1.0, "nothing to see here")]


class KeywordProvider:
    name, version = "keyword-provider", "0.1"
    _HARDSHIP = (
        "medical bills",
        "chemotherapy",
        "funeral",
        "flood",
        "crop failure",
        "pay cut",
        "retrenched",
        "laid-off",
        "unpaid leave",
        "can't make ends meet",
    )

    def classify(self, text: str, speaker: str, lang: str | None) -> list[ProviderFinding]:
        low = text.lower()
        if speaker == "BORROWER" and any(k in low for k in self._HARDSHIP):
            return [ProviderFinding("HARDSHIP", 0.8, "keyword")]
        return []
