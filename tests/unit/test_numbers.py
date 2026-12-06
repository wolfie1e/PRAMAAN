from datetime import date

import pytest

from pramaan.semantic.claims import extract_claims
from pramaan.semantic.numbers import extract_amounts, extract_percentages


@pytest.mark.parametrize(
    ("text", "rupees"),
    [
        ("Your outstanding is ₹38,500.", 38500),
        ("pay 38500 rupees", 38500),
        ("thirty eight thousand five hundred rupees", 38500),
        ("1.5 lakh", 150000),
        ("I will pay 5k tomorrow", 5000),
        ("main paanch hazaar de sakta hoon", 5000),  # Hinglish
        ("dedh lakh", 150000),  # Hindi fractional idiom
        ("naan pathu aayiram kudukaren", 10000),  # Tanglish
        ("padihenu vela istanu", 15000),  # Telugu (romanised)
        ("मैं पाँच हज़ार दूँगा", 5000),  # Devanagari
        ("साढ़े तीन हज़ार", 3500),
        ("நான் ஐந்து ஆயிரம் தருவேன்", 5000),  # Tamil script
        ("ఐదు వేలు ఇస్తాను", 5000),  # Telugu script
        ("₹४,२००", 4200),  # Devanagari digits
    ],
)
def test_amounts_multilingual(text, rupees):
    assert [a.paise for a in extract_amounts(text)][-1] == rupees * 100


@pytest.mark.parametrize(
    "text",
    ["call me at 4 pm", "give me 2 days", "on the 5th", "I'll pay by 10 Jan 2026", "due on 10/01/2027"],
)
def test_non_amounts_are_not_money(text):
    assert extract_amounts(text) == []


def test_dates_never_become_amounts():
    assert [a.paise for a in extract_amounts("I'll pay 5000 by 10 Jan 2026")] == [500000]


def test_confusable_number_words_carry_alternatives():
    (m,) = extract_amounts("fifteen thousand rupees")
    assert m.paise == 1500000 and 5000000 in m.confusable_alternatives


def test_percentages():
    assert extract_percentages("a 20% discount") == [2000]


def test_claim_kinds_and_year_rollover():
    claims = extract_claims("Your EMI of ₹4,200 is due on 10 January.", ref_date=date(2026, 12, 5))
    kinds = {c.kind.value: c for c in claims}
    assert kinds["EMI_AMOUNT"].amount_paise == 420000
    assert kinds["DUE_DATE"].on_date == date(2027, 1, 10)


def test_year_is_not_an_amount_in_claims():
    claims = extract_claims("Please pay ₹12,000 by 15 December 2026.")
    assert [c.amount_paise for c in claims if c.amount_paise] == [1200000]
