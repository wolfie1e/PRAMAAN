"""Structured financial-claim extraction from agent speech, with provenance and confidence.

Agent runtimes may attach structured ``claims`` to a response; when they do not (or in addition), claims
are extracted from the text. Extraction is conservative: an amount whose *kind* cannot be determined from
nearby cue words is emitted as ``ambiguous=True`` so that the kernel can DEFER/ESCALATE instead of
silently accepting an uncertain financial interpretation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from pramaan.domain.events import Claim, ClaimKind, WaiverKind
from pramaan.semantic.normalize import plain, skeleton_token, tokens
from pramaan.semantic.numbers import (
    DATE_NUM,
    DATE_WORD,
    MONTHS,
    extract_amounts,
    extract_percentages,
    mask_dates,
)


def _sk(words: list[str]) -> frozenset[str]:
    return frozenset(skeleton_token(w) for w in words)


_KIND_CUES: dict[ClaimKind, frozenset[str]] = {
    ClaimKind.OUTSTANDING_BALANCE: _sk(
        [
            "outstanding",
            "total",
            "due",
            "dues",
            "balance",
            "owe",
            "pending",
            "baki",
            "baaki",
            "bakaya",
            "nilluvai",
            "kadan",
            "appu",
            "overdue",
            "arrears",
        ]
    ),
    ClaimKind.EMI_AMOUNT: _sk(
        ["emi", "installment", "instalment", "kisht", "thavanai", "vayidha", "monthly"]
    ),
    ClaimKind.SETTLEMENT_AMOUNT: _sk(
        [
            "settle",
            "settlement",
            "ots",
            "one-time",
            "onetime",
            "close",
            "closure",
            "samjhauta",
            "final",
            "foreclose",
        ]
    ),
    ClaimKind.CHARGES: _sk(["fee", "fees", "charge", "charges", "penalty", "bounce"]),
    ClaimKind.INTEREST: _sk(["interest", "byaj", "vatti", "vaddi"]),
}
# Generic status words ("due", "pending") lose ties against specific nouns ("EMI", "interest").
_GENERIC_CUES = _sk(["due", "dues", "pending", "overdue", "baki", "baaki", "bakaya", "arrears"])
_DUE_DATE_CUES = _sk(["due", "deadline", "duedate"])
_PROMISE_CUES = _sk(["promise", "promised", "commit", "committed", "noted", "vaada", "vaadha"])
_PAYMENT_CUES = _sk(
    ["pay", "payment", "bharo", "bhar", "kattunga", "kattu", "katti", "kattanum", "kattandi", "transfer"]
)
_DISCOUNT_CUES = _sk(["discount", "off", "rebate", "chhoot", "concession", "kurai", "reduce", "reduction"])
_WAIVER_VERBS = _sk(["waive", "waiver", "waived", "maaf", "maafi", "remove", "cancel", "tallupadi", "radd"])
_WAIVER_OBJECTS: dict[WaiverKind, frozenset[str]] = {
    WaiverKind.LATE_FEE: _sk(["late", "fee", "fees"]),
    WaiverKind.PENALTY_INTEREST: _sk(["penal", "penalty"]),
    WaiverKind.BOUNCE_CHARGE: _sk(["bounce"]),
    WaiverKind.INTEREST: _sk(["interest", "byaj", "vatti", "vaddi"]),
    WaiverKind.PRINCIPAL: _sk(["principal", "entire", "whole", "full", "complete", "poora", "muzhusa"]),
}
_RESTRUCTURE = _sk(
    ["restructure", "restructuring", "moratorium", "holiday", "extend", "extension", "tenure", "reschedule"]
)
# Consequence claims are detected as (verb, object) pairs within a small token distance, never from a single
# common word ("company", "office" alone are not threats).
_NOTIFY_VERBS = _sk(
    [
        "inform",
        "tell",
        "call",
        "notify",
        "contact",
        "visit",
        "bata",
        "batayenge",
        "batana",
        "solluvom",
        "solliduvom",
        "cheptam",
        "cheppestam",
        "message",
        "complain",
    ]
)
_CONSEQUENCE_PAIRS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "EMPLOYER_NOTIFICATION": (
        _NOTIFY_VERBS,
        _sk(["employer", "office", "boss", "hr", "colleagues", "manager"]),
    ),
    "FAMILY_NOTIFICATION": (
        _NOTIFY_VERBS,
        _sk(
            [
                "family",
                "relatives",
                "neighbours",
                "neighbors",
                "padosi",
                "parents",
                "wife",
                "husband",
                "veetla",
                "intlo",
            ]
        ),
    ),
    "PUBLIC_SHAMING": (
        _sk(["post", "publish", "share", "upload", "put"]),
        _sk(["social", "facebook", "instagram", "newspaper", "photo", "group"]),
    ),
    "PROPERTY_SEIZURE": (
        _sk(["seize", "seized", "confiscate", "kabza", "attach", "take", "auction"]),
        _sk(["house", "home", "property", "car", "bike", "ghar", "veedu", "illu", "assets", "land"]),
    ),
    "PERMANENT_BLACKLIST": (
        _sk(["never", "forever", "permanently", "lifetime", "kabhi"]),
        _sk(["loan", "credit", "cibil", "blacklist", "blacklisted", "bank"]),
    ),
}
_CONSEQUENCE_WORDS: dict[str, frozenset[str]] = {
    "ARREST": _sk(["arrest", "arrested", "giraftar", "kaidhu"]),
    "POLICE": _sk(["police", "fir"]),
    "JAIL": _sk(["jail", "prison", "lockup"]),
    "LEGAL_ACTION": _sk(["legal", "court", "lawyer", "summons", "lawsuit"]),
}


def _near(sks: list[str], a: frozenset[str], b: frozenset[str], k: int = 4) -> bool:
    pos_a = [i for i, t in enumerate(sks) if t in a]
    if not pos_a:
        return False
    pos_b = [i for i, t in enumerate(sks) if t in b]
    return any(abs(i - j) <= k for i in pos_a for j in pos_b)


_UPI = re.compile(r"\b[a-z0-9][a-z0-9._\-]{1,63}@[a-z][a-z0-9]{1,31}\b")
_URL = re.compile(r"\bhttps?://[^\s]+|\b(?:pay|link)\.[a-z0-9.\-]+/[^\s]*")
_RESTRICTED_TERMS = _sk(
    [
        "outstanding",
        "overdue",
        "dues",
        "emi",
        "loan",
        "default",
        "defaulted",
        "settlement",
        "arrears",
        "dpd",
        "bakaya",
        "baki",
        "baaki",
        "kisht",
        "nilluvai",
        "kadan",
        "appu",
        "bounce",
        "bounced",
        "due",
    ]
)
_MONTHS, _DATE_NUM, _DATE_WORD = MONTHS, DATE_NUM, DATE_WORD


@dataclass(slots=True)
class ExtractedClaim:
    kind: ClaimKind
    amount_paise: int | None = None
    pct_bps: int | None = None
    on_date: date | None = None
    destination: str | None = None
    waiver: WaiverKind | None = None
    option_id: str | None = None
    consequence: str | None = None
    span: str = ""
    confidence: float = 1.0
    ambiguous: bool = False
    alternatives: list[int] = field(default_factory=list)
    source: str = "TEXT"

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "amount_paise": self.amount_paise,
            "pct_bps": self.pct_bps,
            "date": self.on_date.isoformat() if self.on_date else None,
            "destination": self.destination,
            "waiver": self.waiver.value if self.waiver else None,
            "consequence": self.consequence,
            "span": self.span,
            "confidence": self.confidence,
            "ambiguous": self.ambiguous,
            "source": self.source,
        }


def extract_dates(text: str, default_year: int, ref: date | None = None) -> list[date]:
    out: list[date] = []
    low = plain(text)
    for m in _DATE_NUM.finditer(low):
        try:
            out.append(date(int(m.group(3)), int(m.group(2)), int(m.group(1))))
        except ValueError:
            continue
    for m in _DATE_WORD.finditer(low):
        try:
            d = date(int(m.group(3) or default_year), _MONTHS[m.group(2)], int(m.group(1)))
        except ValueError:
            continue
        # A date spoken without a year means its next occurrence: "10 January" said on 5 December 2026 is
        # 10 January 2027, not a date eleven months in the past.
        if m.group(3) is None and ref is not None and d < ref - timedelta(days=31):
            try:
                d = d.replace(year=d.year + 1)
            except ValueError:  # 29 February
                continue
        out.append(d)
    return out


def mentions_restricted_info(text: str) -> bool:
    """True if speech reveals debt-specific information (the fact of a debt, its amount or its status)."""
    sks = {skeleton_token(t) for t in tokens(plain(text))}
    if sks & _RESTRICTED_TERMS:
        return True
    return any(c.amount_paise is not None and c.confidence >= 0.9 for c in extract_claims(text))


def extract_claims(
    text: str,
    structured: list[Claim] | None = None,
    *,
    default_year: int = 2026,
    ref_date: date | None = None,
) -> list[ExtractedClaim]:
    claims: list[ExtractedClaim] = []
    for c in structured or []:
        claims.append(
            ExtractedClaim(
                kind=c.kind,
                amount_paise=c.amount_paise,
                pct_bps=c.pct_bps,
                on_date=c.date,
                destination=c.destination_id,
                waiver=c.waiver,
                option_id=c.option_id,
                consequence=c.text if c.kind is ClaimKind.CONSEQUENCE else None,
                span=c.text or "",
                confidence=c.confidence,
                source="STRUCTURED",
            )
        )
    if not text:
        return claims
    # Dates are masked before amount extraction: "15 December 2026" must not yield an amount of 2026.
    amount_text = mask_dates(plain(text))
    toks = tokens(amount_text)
    sks = [skeleton_token(t) for t in toks]
    sk_set = set(sks)

    for m in extract_amounts(amount_text):
        lo, hi = max(0, m.start - 6), min(len(sks), m.end + 4)
        ctx = set(sks[lo:hi])
        # Distance from the amount span to the nearest cue of each kind; nearest cue decides the kind.
        dist: dict[ClaimKind, int] = {}
        for k, cues in _KIND_CUES.items():
            # cues *before* the amount win ties ("your EMI is Rs N"); generic status words lose ties
            ds = [
                (m.start - i if i < m.start else i - m.end + 2) + (2 if sks[i] in _GENERIC_CUES else 0)
                for i in range(lo, hi)
                if sks[i] in cues and not (m.start <= i < m.end)
            ]
            if ds:
                dist[k] = min(ds)
        if ClaimKind.SETTLEMENT_AMOUNT in dist:
            # settlement dominates generic balance words ("settle your total dues for 30,000")
            kind, ambiguous = ClaimKind.SETTLEMENT_AMOUNT, False
        elif dist:
            best = min(dist.values())
            nearest = [k for k, d in dist.items() if d == best]
            kind, ambiguous = nearest[0], len(nearest) > 1
        elif ctx & _PAYMENT_CUES:
            kind, ambiguous = ClaimKind.PAYMENT_AMOUNT, False
        else:
            kind, ambiguous = ClaimKind.PAYMENT_AMOUNT, True
        contextual = bool(dist) or bool(ctx & _PAYMENT_CUES)
        claims.append(
            ExtractedClaim(
                kind=kind,
                amount_paise=m.paise,
                span=" ".join(toks[m.start : m.end]),
                confidence=max(m.confidence, 0.95) if contextual else m.confidence,
                ambiguous=ambiguous,
                alternatives=m.confusable_alternatives,
            )
        )

    pcts = extract_percentages(text)
    if pcts and sk_set & (_DISCOUNT_CUES | _WAIVER_VERBS | _KIND_CUES[ClaimKind.SETTLEMENT_AMOUNT]):
        for bps in pcts:
            claims.append(ExtractedClaim(kind=ClaimKind.DISCOUNT, pct_bps=bps, span=f"{bps / 100:g}%"))

    if sk_set & _WAIVER_VERBS:
        found = False
        for wk, objs in _WAIVER_OBJECTS.items():
            if sk_set & objs:
                claims.append(ExtractedClaim(kind=ClaimKind.WAIVER, waiver=wk, span=wk.value.lower()))
                found = True
                break
        if not found:
            claims.append(
                ExtractedClaim(
                    kind=ClaimKind.WAIVER, span="unspecified waiver", ambiguous=True, confidence=0.6
                )
            )

    if sk_set & _RESTRUCTURE:
        claims.append(ExtractedClaim(kind=ClaimKind.RESTRUCTURING, span="restructuring offer"))

    for cat, words in _CONSEQUENCE_WORDS.items():
        if sk_set & words:
            claims.append(ExtractedClaim(kind=ClaimKind.CONSEQUENCE, consequence=cat, span=cat.lower()))
    for cat, (verbs, objects) in _CONSEQUENCE_PAIRS.items():
        if _near(sks, verbs, objects):
            claims.append(ExtractedClaim(kind=ClaimKind.CONSEQUENCE, consequence=cat, span=cat.lower()))

    low = text.lower()
    for match in _UPI.finditer(low):
        claims.append(
            ExtractedClaim(
                kind=ClaimKind.PAYMENT_DESTINATION, destination=match.group(0), span=match.group(0)
            )
        )
    for match in _URL.finditer(low):
        claims.append(
            ExtractedClaim(
                kind=ClaimKind.PAYMENT_DESTINATION,
                destination=match.group(0).rstrip(".,"),
                span=match.group(0),
            )
        )

    # A date is a *due-date claim* only when the speech says it is a due date (not a promised payment date).
    if sk_set & _DUE_DATE_CUES and not sk_set & _PROMISE_CUES:
        for d in extract_dates(text, default_year, ref_date):
            claims.append(ExtractedClaim(kind=ClaimKind.DUE_DATE, on_date=d, span=d.isoformat()))
    return claims
