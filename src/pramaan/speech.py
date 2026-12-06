"""Bounded simulated stream buffer ahead of the exact-generation approval gate."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Literal

Strategy = Literal["token", "clause", "sentence"]
BOUNDARIES = {
    "token": re.compile(r"\s"),
    "clause": re.compile(r"[,;:.!?।]"),
    "sentence": re.compile(r"[.!?।]"),
}
MAX_TEXT = 4000


@dataclass(slots=True)
class SpeechBuffer:
    """Track candidate boundaries while buffering a whole semantic unit for approval.

    A boundary is useful for observation. Only the complete text can be sent through the
    gateway, since a later fragment can change the meaning of a prior amount or phrase.
    """

    strategy: Strategy = "sentence"
    _pieces: list[str] = field(default_factory=list, init=False)
    _length: int = field(default=0, init=False)
    _closed: bool = field(default=False, init=False)
    boundaries: int = field(default=0, init=False)

    def push(self, fragment: str) -> None:
        if self._closed:
            raise ValueError("generation is closed")
        if self._length + len(fragment) > MAX_TEXT:
            self.cancel()
            raise ValueError("generation exceeds the protocol text limit")
        if fragment:
            self._pieces.append(fragment)
            self._length += len(fragment)
            self.boundaries += sum(1 for _ in BOUNDARIES[self.strategy].finditer(fragment))

    def cancel(self) -> None:
        self._pieces.clear()
        self._closed = True

    def finish(self) -> str:
        if self._closed:
            raise ValueError("generation is closed")
        text = "".join(self._pieces)
        self.cancel()
        return text


def compare_buffers() -> list[dict[str, int | str | None]]:
    """Compare boundary timing on a fixed local stream, with no audio or token inference."""
    fragments = ("Your outstanding ", "balance is ₹38,", "500. ", "Would you like the ", "repayment options?")
    results: list[dict[str, int | str | None]] = []
    for strategy in ("token", "clause", "sentence"):
        buffer = SpeechBuffer(strategy)
        begin = perf_counter_ns()
        first = None
        for index, chunk in enumerate(fragments, start=1):
            buffer.push(chunk)
            if buffer.boundaries and first is None:
                first = index
        completed = buffer.finish()
        assert completed == "".join(fragments)
        results.append(
            {
                "strategy": strategy,
                "first_boundary_after_fragment": first,
                "eligible_for_gateway_after_fragment": len(fragments),
                "boundaries": buffer.boundaries,
                "buffer_microseconds": (perf_counter_ns() - begin) // 1000,
            }
        )
    return results
