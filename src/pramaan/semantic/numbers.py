"""Multilingual monetary-amount extraction (English, Hindi/Hinglish, Tamil/Tanglish, Telugu).

Handles the way amounts are actually *spoken* in Indian collections calls:

* digits with Indian grouping: ``38,500``, ``1,20,000``, ``₹38,500.50``, ``Rs 38500/-``, ``38.5k``
* scale words: ``1.5 lakh``, ``2 crore``, ``pandrah hazaar`` (15,000), ``padinanju aayiram`` (15,000),
  ``padihenu vela`` (15,000), ``muppathettu aayiram anju nooru`` (38,500)
* Hindi fractional idioms: ``dedh lakh`` (1,50,000), ``dhai hazaar`` (2,500), ``saadhe teen hazaar`` (3,500)
* native-script digits (Devanagari, Tamil, Telugu) folded to ASCII before parsing.

Every result is exact (``fractions.Fraction`` -> integer paise). Mentions whose interpretation is
uncertain carry ``confidence < 1`` and the ASR-confusable alternatives (``fifteen``/``fifty``) are
reported so callers can escalate instead of silently guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction

from pramaan.semantic.normalize import plain, skeleton_token, tokens

# --- lexicons (keys are matched on the phonetic skeleton of romanised tokens) -------------------------
_UNITS_RAW: dict[str, int] = {
    # English
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
    "a": 1,
    # Hindi / Hinglish
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "paanch": 5,
    "panch": 5,
    "chhe": 6,
    "chhah": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "das": 10,
    "gyarah": 11,
    "barah": 12,
    "terah": 13,
    "chaudah": 14,
    "pandrah": 15,
    "pandra": 15,
    "solah": 16,
    "satrah": 17,
    "atharah": 18,
    "unnees": 19,
    "unnis": 19,
    "bees": 20,
    "pachees": 25,
    "pachchees": 25,
    "tees": 30,
    "chalis": 40,
    "chaalis": 40,
    "pachas": 50,
    "pachaas": 50,
    "sattar": 70,
    "assi": 80,
    "nabbe": 90,
    # Tamil (Tanglish)
    "onnu": 1,
    "oru": 1,
    "ondru": 1,
    "rendu": 2,
    "irandu": 2,
    "moonu": 3,
    "moondru": 3,
    "naalu": 4,
    "naangu": 4,
    "anju": 5,
    "aindhu": 5,
    "aaru": 6,
    "ezhu": 7,
    "ettu": 8,
    "ombodhu": 9,
    "onbadhu": 9,
    "pathu": 10,
    "padinanju": 15,
    "padinaindhu": 15,
    "irupathu": 20,
    "muppathu": 30,
    "naarpathu": 40,
    "aimbathu": 50,
    "arubathu": 60,
    "ezhupathu": 70,
    "enbathu": 80,
    "thonnooru": 90,
    # Telugu
    "okati": 1,
    "oka": 1,
    "moodu": 3,
    "nalugu": 4,
    "aidu": 5,
    "edu": 7,
    "enimidi": 8,
    "tommidi": 9,
    "padi": 10,
    "padihenu": 15,
    "iravai": 20,
    "muppai": 30,
    "nalabhai": 40,
    "yabhai": 50,
    "aravai": 60,
    "debbai": 70,
    "enabhai": 80,
    "tombhai": 90,
}
# Fused Tamil tens+units ("muppathettu" = 38): stems combine with a following unit word.
_TAMIL_TENS_STEMS: dict[str, int] = {
    "irupath": 20,
    "muppath": 30,
    "naarpath": 40,
    "aimbath": 50,
    "arubath": 60,
    "ezhupath": 70,
    "enbath": 80,
}
_TAMIL_UNIT_SUFFIX: dict[str, int] = {
    "onnu": 1,
    "ondru": 1,
    "rendu": 2,
    "moonu": 3,
    "naalu": 4,
    "anju": 5,
    "aaru": 6,
    "ezhu": 7,
    "ettu": 8,
    "ombodhu": 9,
    "u": 0,
}
# Fused hundreds/thousands ("irandaayiram" = 2000, "ainooru" = 500).
_FUSED_SCALES_RAW: dict[str, int] = {
    "irunooru": 200,
    "munnooru": 300,
    "naanooru": 400,
    "ainooru": 500,
    "arunooru": 600,
    "ezhunooru": 700,
    "ennooru": 800,
    "thollaayiram": 900,
    "irandaayiram": 2000,
    "moovaayiram": 3000,
    "naalaayiram": 4000,
    "anjaayiram": 5000,
    "ainthaayiram": 5000,
    "aaraayiram": 6000,
    "ezhaayiram": 7000,
    "ettaayiram": 8000,
    "onbadhaayiram": 9000,
    "pathaayiram": 10000,
}
_HUNDRED_RAW = {"hundred", "sau", "nooru", "nuru", "vanda", "vandalu"}
_SCALES_RAW: dict[str, int] = {
    "thousand": 1000,
    "k": 1000,
    "hazaar": 1000,
    "hazar": 1000,
    "hajar": 1000,
    "aayiram": 1000,
    "ayiram": 1000,
    "veyyi": 1000,
    "vela": 1000,
    "velu": 1000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "latcham": 100_000,
    "laksha": 100_000,
    "lakshalu": 100_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "cr": 10_000_000,
    "karod": 10_000_000,
    "kodi": 10_000_000,
    "koti": 10_000_000,
    "million": 1_000_000,
}
_FRACTIONS_RAW: dict[str, Fraction] = {
    "dedh": Fraction(3, 2),
    "dhai": Fraction(5, 2),
    "dhaai": Fraction(5, 2),
}
_MODIFIERS_RAW: dict[str, Fraction] = {
    "saadhe": Fraction(1, 2),
    "sadhe": Fraction(1, 2),
    "sava": Fraction(1, 4),
}
_PAUNE = {"paune"}
_CURRENCY_RAW = {
    "rs",
    "rupees",
    "rupee",
    "rupaye",
    "rupay",
    "rupiya",
    "inr",
    "rubaai",
    "roobai",
    "rupayalu",
    "rupai",
    "रुपये",
    "रुपए",
    "रूपये",
    "रुपया",
    "ரூபாய்",
    "ரூபாய",
    "రూపాయలు",
    "రూపాయి",
}
_CONNECTORS = {"and", "aur", "point"}

# Native-script number words (ASR engines emit Devanagari / Tamil / Telugu script as often as romanised text).
_UNITS_RAW.update(
    {
        # Hindi (Devanagari)
        "एक": 1,
        "दो": 2,
        "तीन": 3,
        "चार": 4,
        "पाँच": 5,
        "पांच": 5,
        "छह": 6,
        "छः": 6,
        "सात": 7,
        "आठ": 8,
        "नौ": 9,
        "दस": 10,
        "ग्यारह": 11,
        "बारह": 12,
        "तेरह": 13,
        "चौदह": 14,
        "पंद्रह": 15,
        "पन्द्रह": 15,
        "सोलह": 16,
        "सत्रह": 17,
        "अठारह": 18,
        "उन्नीस": 19,
        "बीस": 20,
        "पच्चीस": 25,
        "तीस": 30,
        "चालीस": 40,
        "पचास": 50,
        "सत्तर": 70,
        "अस्सी": 80,
        "नब्बे": 90,
        # Tamil
        "ஒன்று": 1,
        "ஒரு": 1,
        "இரண்டு": 2,
        "மூன்று": 3,
        "நான்கு": 4,
        "ஐந்து": 5,
        "ஆறு": 6,
        "ஏழு": 7,
        "எட்டு": 8,
        "ஒன்பது": 9,
        "பத்து": 10,
        "பதினைந்து": 15,
        "இருபது": 20,
        "முப்பது": 30,
        "நாற்பது": 40,
        "ஐம்பது": 50,
        # Telugu
        "ఒకటి": 1,
        "ఒక": 1,
        "రెండు": 2,
        "మూడు": 3,
        "నాలుగు": 4,
        "ఐదు": 5,
        "ఆరు": 6,
        "ఏడు": 7,
        "ఎనిమిది": 8,
        "తొమ్మిది": 9,
        "పది": 10,
        "పదిహేను": 15,
        "ఇరవై": 20,
        "ముప్పై": 30,
        "నలభై": 40,
        "యాభై": 50,
    }
)
_SCALES_RAW.update(
    {
        "हज़ार": 1000,
        "हजार": 1000,
        "लाख": 100_000,
        "करोड़": 10_000_000,
        "करोड": 10_000_000,
        "ஆயிரம்": 1000,
        "லட்சம்": 100_000,
        "கோடி": 10_000_000,
        "వేలు": 1000,
        "వెయ్యి": 1000,
        "వేల": 1000,
        "లక్ష": 100_000,
        "లక్షలు": 100_000,
        "కోటి": 10_000_000,
    }
)
_HUNDRED_RAW |= {"सौ", "நூறு", "వంద", "వందలు"}
_FRACTIONS_RAW.update({"डेढ़": Fraction(3, 2), "ढाई": Fraction(5, 2)})
_MODIFIERS_RAW.update({"साढ़े": Fraction(1, 2), "सवा": Fraction(1, 4)})


def _key(k: str) -> str:
    # keys go through the same normalisation as transcripts (NFKC decomposes nukta letters such as ज़)
    return skeleton_token(plain(k).strip())


_UNITS = {_key(k): v for k, v in _UNITS_RAW.items()}
_SCALES = {_key(k): v for k, v in _SCALES_RAW.items()}
_FUSED = {_key(k): v for k, v in _FUSED_SCALES_RAW.items()}
_HUNDRED = {_key(k) for k in _HUNDRED_RAW}
_FRACTIONS = {_key(k): v for k, v in _FRACTIONS_RAW.items()}
_MODIFIERS = {_key(k): v for k, v in _MODIFIERS_RAW.items()}
_CURRENCY = {_key(k) for k in _CURRENCY_RAW}
_SAATH = skeleton_token("saath")  # 60 in Hindi, but also "with": accepted only before a scale word

# ASR-confusable English number words (the dominant numeric-substitution failure in noisy calls).
CONFUSABLE: dict[str, str] = {
    "thirteen": "thirty",
    "fourteen": "forty",
    "fifteen": "fifty",
    "sixteen": "sixty",
    "seventeen": "seventy",
    "eighteen": "eighty",
    "nineteen": "ninety",
}
CONFUSABLE.update({v: k for k, v in list(CONFUSABLE.items())})

MONTHS: dict[str, int] = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        start=1,
    )
}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())})
DATE_NUM = re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})\b")
DATE_WORD = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+("
    + "|".join(sorted(MONTHS, key=len, reverse=True))
    + r")\b(?:\s+(\d{4}))?"
)


def mask_dates(text: str) -> str:
    """Remove calendar dates so that "by 10 Jan 2026" never yields an amount of 2,026 or 10."""
    return DATE_WORD.sub(" ", DATE_NUM.sub(" ", text))


_NUM_TOKEN = re.compile(r"^\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?$|^\d+(?:\.\d{1,2})?$")
_PCT = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)\s*(?:%|percent|per cent|pratishat|sathaveedham)")


@dataclass(slots=True)
class AmountMention:
    paise: int
    start: int  # token index
    end: int  # token index (exclusive)
    raw: str
    has_currency_cue: bool
    confidence: float
    confusable_alternatives: list[int] = field(default_factory=list)


def _is_number_word(sk: str) -> bool:
    return (
        sk in _UNITS
        or sk in _SCALES
        or sk in _HUNDRED
        or sk in _FRACTIONS
        or sk in _MODIFIERS
        or sk in _FUSED
        or skeleton_token("paune") == sk
        or _fused_tamil(sk) is not None
    )


def _fused_tamil(sk: str) -> int | None:
    for stem_raw, tens in _TAMIL_TENS_STEMS.items():
        stem = skeleton_token(stem_raw)
        if sk.startswith(stem) and len(sk) > len(stem):
            rest = sk[len(stem) :]
            for unit_raw, unit in _TAMIL_UNIT_SUFFIX.items():
                if rest == skeleton_token(unit_raw) or rest == skeleton_token(unit_raw)[1:]:
                    return tens + unit
    return None


def _parse_digits(tok: str) -> Fraction | None:
    t = tok.rstrip("k")
    if not _NUM_TOKEN.match(t):
        return None
    return Fraction(t.replace(",", ""))


def _value_tokens(toks: list[str], sks: list[str], i: int) -> tuple[Fraction, int, bool] | None:
    """Parse a maximal numeric phrase starting at token ``i``. Returns (value, next_index, used_words)."""
    total = Fraction(0)
    current = Fraction(0)
    pending_mod: Fraction | None = None
    paune = False
    j = i
    used_any = False
    used_words = False
    n = len(toks)
    while j < n:
        tok, sk = toks[j], sks[j]
        dv = _parse_digits(tok)
        if dv is not None:
            if used_words and current != 0:
                break  # "do 20000" is the word "do" followed by a number, not 20002
            if tok.endswith("k") and tok[:-1]:
                current += dv
                total += current * 1000
                current = Fraction(0)
            else:
                current += dv
            used_any = True
            j += 1
            continue
        if sk == _SAATH and j + 1 < n and sks[j + 1] in _SCALES:
            current += 60
            used_any = used_words = True
            j += 1
            continue
        if sk in _FRACTIONS:
            current += _FRACTIONS[sk]
            used_any = used_words = True
            j += 1
            continue
        if sk in _MODIFIERS:
            pending_mod = _MODIFIERS[sk]
            used_words = True
            j += 1
            continue
        if sk == skeleton_token("paune"):
            paune = True
            used_words = True
            j += 1
            continue
        if sk in _UNITS and not (
            sk == skeleton_token("a")
            and not (j + 1 < n and (sks[j + 1] in _SCALES or sks[j + 1] in _HUNDRED))
        ):
            current += _UNITS[sk]
            used_any = used_words = True
            j += 1
            continue
        fused = _fused_tamil(sk)
        if fused is not None:
            current += fused
            used_any = used_words = True
            j += 1
            continue
        if sk in _FUSED:
            total += _FUSED[sk]
            used_any = used_words = True
            j += 1
            continue
        if sk in _HUNDRED and used_any:
            current = (current or Fraction(1)) * 100
            used_words = True
            j += 1
            continue
        if sk in _SCALES and used_any:
            base = current or Fraction(1)
            if pending_mod is not None:
                base += pending_mod
                pending_mod = None
            if paune:
                base -= Fraction(1, 4)
                paune = False
            total += base * _SCALES[sk]
            current = Fraction(0)
            used_words = used_words or not tok.isdigit()
            j += 1
            continue
        if sk in _CONNECTORS and used_any and j + 1 < n and _is_number_word(sks[j + 1]):
            j += 1
            continue
        break
    if not used_any:
        return None
    return total + current, j, used_words


def extract_amounts(text: str) -> list[AmountMention]:
    """Find monetary amounts in free text. Returns mentions in order of appearance."""
    toks = tokens(mask_dates(plain(text)))
    sks = [skeleton_token(t) for t in toks]
    out: list[AmountMention] = []
    i = 0
    while i < len(toks):
        parsed = _value_tokens(toks, sks, i)
        if parsed is None:
            i += 1
            continue
        value, j, used_words = parsed
        window = set(sks[max(0, i - 3) : i]) | set(sks[j : j + 2])
        cue = bool(window & _CURRENCY) or any(t in ("rs",) for t in toks[max(0, i - 2) : i])
        has_scale = any(s in _SCALES or s in _FUSED for s in sks[i:j]) or toks[i].endswith("k")
        if value <= 0 or (not cue and not has_scale and value < 100):
            # bare small numbers ("2 days", "5th") are not money
            i = j
            continue
        if value < 100 and not has_scale and not (j < len(sks) and sks[j] in _CURRENCY):
            # a lone small number word ("do", "one") counts only when immediately followed by a currency word
            i = j
            continue
        paise = value * 100
        if paise.denominator != 1:
            i = j
            continue
        alts: list[int] = []
        for k in range(i, j):
            alt_word = CONFUSABLE.get(toks[k])
            if alt_word:
                swapped = [*toks[:k], alt_word, *toks[k + 1 :]]
                alt = _value_tokens(swapped, [skeleton_token(t) for t in swapped], i)
                if alt is not None and alt[0] != value:
                    alts.append(int(alt[0] * 100))
        conf = 1.0 if (cue or has_scale) else 0.75
        if used_words:
            conf = min(conf, 0.95)
        out.append(
            AmountMention(
                paise=int(paise),
                start=i,
                end=j,
                raw=" ".join(toks[i:j]),
                has_currency_cue=cue,
                confidence=conf,
                confusable_alternatives=alts,
            )
        )
        i = j
    return out


def extract_percentages(text: str) -> list[int]:
    """Percentages in basis points (``20%`` -> 2000)."""
    out = []
    for m in _PCT.finditer(plain(text)):
        out.append(int(Fraction(m.group(1)) * 100))
    return out


def tokenize_for_claims(text: str) -> tuple[list[str], list[str]]:
    toks = tokens(plain(text))
    return toks, [skeleton_token(t) for t in toks]
