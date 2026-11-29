from datetime import date
from decimal import Decimal

from ledgerline.parsing import parse_amount, parse_date


def test_parse_amount_indian_grouping():
    assert parse_amount("1,23,456.00") == 123456.0


def test_parse_amount_rupee_symbol():
    assert parse_amount("₹ 2,480.00") == 2480.0


def test_parse_amount_passes_numbers_through():
    # B5: the exact decimal 1789.2, not the binary float 1789.2000000000000454...
    assert parse_amount(1789.2) == Decimal("1789.2")


def test_parse_amount_empty_is_none():
    assert parse_amount("") is None


def test_parse_date_iso():
    assert parse_date("2026-04-25") == date(2026, 4, 25)


def test_parse_date_with_slashes_is_day_first():
    # AP_POLICY s1: Indian vendors print day first. The starter's test asserted 4 March (month first).
    assert parse_date("03/04/2026") == date(2026, 4, 3)


def test_parse_date_day_first_when_unambiguous():
    assert parse_date("25/04/2026") == date(2026, 4, 25)
