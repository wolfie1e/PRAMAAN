import pytest

from pramaan.domain.money import (
    MoneyError,
    discount_bps_ceil,
    format_inr,
    min_settlement_paise,
    rupees_to_paise,
)


@pytest.mark.parametrize(
    ("raw", "paise"),
    [("38,500", 3850000), ("38500.5", 3850050), ("1,20,000.00", 12000000), (0, 0), ("0.01", 1)],
)
def test_rupees_to_paise_exact(raw, paise):
    assert rupees_to_paise(raw) == paise


@pytest.mark.parametrize("bad", ["-5", "1.001", "abc", "", "1e3", "NaN"])
def test_rupees_to_paise_rejects(bad):
    with pytest.raises(MoneyError):
        rupees_to_paise(bad)


def test_indian_grouping():
    assert format_inr(3850050) == "₹38,500.50"
    assert format_inr(1234567800) == "₹1,23,45,678"


def test_settlement_floor_and_discount_are_conservative():
    # 20% maximum discount on ₹38,500 -> floor ₹30,800; an offer exactly at the floor is exactly 20%
    assert min_settlement_paise(3850000, 2000) == 3080000
    assert discount_bps_ceil(3850000, 3080000) == 2000
    # one paisa below the floor rounds the discount *up* past the limit (never in the agent's favour)
    assert discount_bps_ceil(3850000, 3079999) > 2000
