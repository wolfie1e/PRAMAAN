"""Exact monetary arithmetic.

All amounts are integer *paise* (INR minor units, 1 rupee = 100 paise). Floats never touch money:
parsing goes through :class:`decimal.Decimal`, every ratio is computed with integer arithmetic and
rounding direction is always chosen to be *conservative for the borrower-protection invariant* being
checked (e.g. the minimum permissible settlement is rounded **up**, so rounding can never widen an
agent's delegated authority).
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

PAISE_PER_RUPEE = 100
BPS_DENOMINATOR = 10_000
# 10^13 paise = 1 lakh crore rupees: far above any retail collections balance, small enough to keep
# all products inside int64 for SQLite and JSON consumers.
MAX_PAISE = 10**13


_PLAIN_DECIMAL = re.compile(r"-?\d+(?:\.\d+)?")


class MoneyError(ValueError):
    """Raised for invalid monetary representations (NaN, too many decimals, negative, overflow)."""


def rupees_to_paise(value: str | int | Decimal, *, allow_negative: bool = False) -> int:
    """Convert a rupee amount to integer paise exactly.

    Accepts ``"38500"``, ``"38,500.50"``, ``"₹ 1,20,000"``, ``Decimal("12.5")`` or ``int``. Rejects
    more than two decimal places instead of silently rounding: a financial claim of ``12.345`` rupees
    is malformed, not approximately 12.35.
    """
    if isinstance(value, bool):  # bool is an int subclass; never a valid amount
        raise MoneyError("boolean is not a monetary amount")
    if isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, Decimal):
        dec = value
    elif isinstance(value, str):
        cleaned = (
            value.strip()
            .replace("₹", "")
            .replace("INR", "")
            .replace("Rs.", "")
            .replace("Rs", "")
            .replace(",", "")
            .replace("/-", "")
            .strip()
        )
        if not cleaned:
            raise MoneyError(f"empty amount: {value!r}")
        if not _PLAIN_DECIMAL.fullmatch(cleaned):  # no exponents ("1e3"), signs-in-the-middle, NaN, spaces
            raise MoneyError(f"not a plain decimal amount: {value!r}")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise MoneyError(f"not a number: {value!r}") from exc
    else:
        raise MoneyError(f"unsupported amount type: {type(value).__name__}")

    if not dec.is_finite():
        raise MoneyError(f"non-finite amount: {value!r}")
    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2 and dec != dec.quantize(Decimal("0.01")):
        raise MoneyError(f"more than two decimal places: {value!r}")
    paise = int(dec * PAISE_PER_RUPEE)
    if paise < 0 and not allow_negative:
        raise MoneyError(f"negative amount: {value!r}")
    if abs(paise) > MAX_PAISE:
        raise MoneyError(f"amount out of range: {value!r}")
    return paise


def round_half_up_to_rupee(paise: int) -> int:
    """Round paise to the nearest whole rupee, halves away from zero (``38500.50 -> 38501``)."""
    if paise < 0:
        return -round_half_up_to_rupee(-paise)
    rupees, rem = divmod(paise, PAISE_PER_RUPEE)
    if rem >= PAISE_PER_RUPEE // 2:
        rupees += 1
    return rupees * PAISE_PER_RUPEE


def min_settlement_paise(total_due_paise: int, max_discount_bps: int) -> int:
    """Smallest settlement amount an agent with ``max_discount_bps`` authority may offer.

    ``ceil(total * (10000 - bps) / 10000)`` computed in integers. Rounding up guarantees the
    discount actually granted never exceeds the delegated authority by even one paisa.
    """
    if not 0 <= max_discount_bps <= BPS_DENOMINATOR:
        raise MoneyError(f"discount authority out of range: {max_discount_bps} bps")
    if total_due_paise < 0:
        raise MoneyError("negative total due")
    numerator = total_due_paise * (BPS_DENOMINATOR - max_discount_bps)
    return -(-numerator // BPS_DENOMINATOR)


def discount_bps_ceil(total_due_paise: int, offer_paise: int) -> int:
    """Discount implied by an offer, in basis points, rounded **up** (conservative)."""
    if total_due_paise <= 0:
        return 0 if offer_paise >= total_due_paise else BPS_DENOMINATOR
    waived = max(total_due_paise - offer_paise, 0)
    return -(-(waived * BPS_DENOMINATOR) // total_due_paise)


def _group_indian(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts: list[str] = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join([*parts, tail])


def format_inr(paise: int) -> str:
    """Render paise with Indian digit grouping: ``3850050 -> '₹38,500.50'``, ``12000000 -> '₹1,20,000'``."""
    sign = "-" if paise < 0 else ""
    rupees, rem = divmod(abs(paise), PAISE_PER_RUPEE)
    body = _group_indian(rupees)
    return f"{sign}₹{body}" + (f".{rem:02d}" if rem else "")
