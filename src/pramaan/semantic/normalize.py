"""Text normalisation for code-switched Indian-language transcripts.

Two views of every utterance are produced:

* ``plain``   - NFKC, lower-cased, Unicode digits folded to ASCII, punctuation spaced out.
* ``skeleton``- a phonetic skeleton for *romanised* Indic text. Transliteration of Hindi / Tamil / Telugu
  is not standardised ("mudiyadhu", "mudiyathu", "mudiyaadhu"; "zyada"/"jyada"; "pannunga"/"panunga"), so
  lexicon phrases and transcripts are both reduced to the same skeleton before matching.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_DIGIT_FOLD = {}
for _cp in range(0x0660, 0x1A9A):  # Arabic-Indic .. covers Devanagari, Bengali, Tamil, Telugu digits
    _ch = chr(_cp)
    _d = unicodedata.decimal(_ch, None)
    if _d is not None:
        _DIGIT_FOLD[_cp] = str(_d)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*|[^\sa-z0-9]", re.UNICODE)
_SPACE_PUNCT = re.compile(r"([!?;:\"()\[\]{}])")

# Ordered digraph reductions (longest first) applied to romanised tokens.
_SKELETON_RULES: tuple[tuple[str, str], ...] = (
    ("aa", "a"),
    ("ee", "i"),
    ("ii", "i"),
    ("oo", "u"),
    ("uu", "u"),
    ("ou", "u"),
    ("dh", "d"),
    ("th", "t"),
    ("bh", "b"),
    ("kh", "k"),
    ("gh", "g"),
    ("ph", "p"),
    ("ch", "c"),
    ("sh", "s"),
    ("zh", "l"),
    ("w", "v"),
    ("z", "j"),
)
_REPEAT = re.compile(r"([a-z])\1+")


def plain(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).translate(_DIGIT_FOLD).lower()
    t = t.replace("₹", " rs ").replace("\u200d", "").replace("\u200c", "")
    t = t.replace("'", "").replace("\u2019", "")  # "don't" -> "dont", "i'll" -> "ill"
    t = _SPACE_PUNCT.sub(r" \1 ", t)
    return t


def tokens(text: str) -> list[str]:
    """Tokenise already-``plain`` text. Non-Latin scripts are kept as whole whitespace-separated words."""
    out: list[str] = []
    for chunk in text.split():
        if chunk.isascii():
            out.extend(_TOKEN_RE.findall(chunk))
        else:
            out.append(chunk.strip(".,!?"))
    return [t for t in out if t]


@lru_cache(maxsize=65536)
def skeleton_token(tok: str) -> str:
    if not tok.isascii() or tok.isdigit():
        return tok
    s = tok
    for a, b in _SKELETON_RULES:
        s = s.replace(a, b)
    return _REPEAT.sub(r"\1", s)


def skeleton_tokens(toks: list[str]) -> list[str]:
    return [skeleton_token(t) for t in toks]
