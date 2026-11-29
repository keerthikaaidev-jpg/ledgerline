"""AP_POLICY v3.2 section 1 definitions. Examples are taken from the policy text where it gives one."""
from datetime import date

import pytest

from ledgerline.policy_keys import (
    financial_year,
    is_domestic,
    normalize_gstin,
    normalize_invoice_number,
    normalize_name,
    supplier_key,
)


# ---- normalized invoice number ----------------------------------------------------------------------

def test_invoice_number_policy_example():
    assert normalize_invoice_number("SIS / 26-27 / 0018") == "SIS26270018"


@pytest.mark.parametrize("printed", ["SIS/26-27/0018", "sis 26 27 0018", "SIS#26.27.0018", "SIS-26-27-0018"])
def test_invoice_number_variants_normalize_the_same(printed):
    assert normalize_invoice_number(printed) == "SIS26270018"


def test_invoice_number_leading_zeros_are_significant():
    assert normalize_invoice_number("INV-0018") != normalize_invoice_number("INV-18")


def test_invoice_number_other_characters_are_kept():
    # The policy removes only spaces and / - # . ; anything else is part of the number.
    assert normalize_invoice_number("A_1") == "A_1"


@pytest.mark.parametrize("value", [None, "", " / - "])
def test_invoice_number_missing(value):
    assert normalize_invoice_number(value) is None


# ---- names and GSTINs ---------------------------------------------------------------------------------

def test_name_ignores_case_spaces_and_punctuation():
    assert normalize_name("Orbit Tools Pvt. Ltd.") == normalize_name("ORBIT TOOLS PVT LTD")
    assert normalize_name("Ambica Engineering & Co.") == "ambicaengineeringco"


def test_gstin_is_uppercased_and_stripped():
    assert normalize_gstin(" 27aakcs4821m1zw ") == "27AAKCS4821M1ZW"
    assert normalize_gstin("") is None


# ---- domestic / foreign and supplier key ---------------------------------------------------------------

@pytest.mark.parametrize("currency, expected", [("INR", True), ("inr", True), (None, True), ("USD", False)])
def test_is_domestic(currency, expected):
    assert is_domestic(currency) is expected


def test_supplier_key_domestic_is_gstin_not_name():
    a = supplier_key("INR", "27AAKCS4821M1ZW", "Sitara Industrial Supplies")
    b = supplier_key("INR", "27aakcs4821m1zw", "Some Other Name")
    assert a == b == "GSTIN:27AAKCS4821M1ZW"


def test_supplier_key_domestic_same_name_different_gstin_differs():
    assert supplier_key("INR", "06AAEFO3690B1ZL", "Orbit") != supplier_key("INR", "06AAEFO3390B1ZL", "Orbit")


def test_supplier_key_foreign_is_cleaned_name():
    assert supplier_key("USD", None, "CloudNimbus Inc.") == supplier_key("USD", "", "CLOUDNIMBUS INC")
    assert supplier_key("USD", None, "CloudNimbus Inc.") == "NAME:cloudnimbusinc"


def test_supplier_key_missing():
    assert supplier_key("INR", None, "Sitara") is None
    assert supplier_key("USD", None, None) is None


# ---- financial year ---------------------------------------------------------------------------------

@pytest.mark.parametrize("d, fy", [
    (date(2026, 4, 3), "2026-27"),   # policy example
    (date(2026, 3, 31), "2025-26"),  # policy example
    (date(2026, 4, 1), "2026-27"),
    (date(2027, 1, 15), "2026-27"),
    (date(2099, 6, 1), "2099-00"),
])
def test_financial_year(d, fy):
    assert financial_year(d) == fy


def test_financial_year_missing_date():
    assert financial_year(None) is None
