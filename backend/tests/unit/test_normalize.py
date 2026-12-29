import pytest

from app.canonical import get_schema
from app.pipeline.normalize import (
    NormalizationError,
    Normalizer,
    apply_string_ops,
    parse_bool,
    parse_date,
    parse_datetime,
    parse_int,
    parse_number,
)


@pytest.fixture(scope="module")
def norm():
    return Normalizer(get_schema())


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("$1,299.00", 1299.0),
        ("12,50 €", 12.5),
        ("1.299,00", 1299.0),
        ("1,299", 1299.0),
        ("1,299,000", 1299000.0),
        ("12,5", 12.5),
        (7, 7.0),
        ("  3.5 ", 3.5),
        ("1e3", 1000.0),
        ("12 EUR", 12.0),
    ],
)
def test_parse_number(raw, expected):
    assert parse_number(raw) == expected


@pytest.mark.parametrize("raw", ["abc", "", "  ", True, float("nan"), "$"])
def test_parse_number_rejects(raw):
    with pytest.raises(NormalizationError):
        parse_number(raw)


def test_parse_int_rejects_fractions():
    assert parse_int("12.0") == 12
    with pytest.raises(NormalizationError):
        parse_int("12.5")


@pytest.mark.parametrize(
    "raw,expected", [("Yes", True), ("N", False), (1, True), ("in stock", True), ("0", False), (False, False)]
)
def test_parse_bool(raw, expected):
    assert parse_bool(raw) is expected


def test_parse_bool_rejects():
    with pytest.raises(NormalizationError):
        parse_bool("maybe")


@pytest.mark.parametrize(
    "raw,dayfirst,iso",
    [
        ("2024-03-05", False, "2024-03-05"),
        ("March 5, 2024", False, "2024-03-05"),
        ("05/03/2024", True, "2024-03-05"),
        ("05/03/2024", False, "2024-05-03"),
        ("2024-03-05T10:30:00Z", False, "2024-03-05"),
        ("1709596800", False, "2024-03-05"),
    ],
)
def test_parse_date(raw, dayfirst, iso):
    assert parse_date(raw, dayfirst).isoformat() == iso


def test_parse_date_rejects_garbage():
    with pytest.raises(NormalizationError):
        parse_date("not a date")


def test_datetime_is_converted_to_utc():
    assert parse_datetime("2024-03-05T10:00:00+02:00").isoformat() == "2024-03-05T08:00:00+00:00"
    assert parse_datetime("2024-03-05 10:00").isoformat() == "2024-03-05T10:00:00+00:00"


def test_string_ops():
    assert apply_string_ops("  hELLO   wORLD ", ["trim", "collapse_whitespace", "title"]) == "Hello World"
    with pytest.raises(ValueError):
        apply_string_ops("x", ["nope"])


def test_full_record_normalisation(norm):
    rec, errs = norm.normalize(
        {
            "sku": " ab-100 ",
            "name": "  Acme   Widget ",
            "brand": "ACME CORP",
            "category": " Tools ",
            "price": "€ 10,00",
            "currency": "eur",
            "weight": "2",
            "weight_unit": "lbs",
            "in_stock": "yes",
            "stock_quantity": "1,200",
            "rating": "4.5",
            "release_date": "03/04/2023",
            "tags": "Sale; NEW|sale",
            "supplier_email": " Sales@Acme.COM ",
        }
    )
    assert errs == []
    assert rec["sku"] == "AB-100"
    assert rec["name"] == "Acme Widget"
    assert rec["brand"] == "Acme Corp"
    assert rec["category"] == "tools"
    assert rec["price"] == 10.8 and rec["price_original"] == 10.0 and rec["currency"] == "EUR"
    assert rec["weight"] == pytest.approx(0.9072, abs=1e-4) and rec["weight_unit"] == "lbs"
    assert rec["in_stock"] is True and rec["stock_quantity"] == 1200
    assert rec["release_date"] == "2023-03-04"
    assert rec["tags"] == ["sale", "new"]  # trimmed, lower-cased, de-duplicated, split on , ; |
    assert rec["supplier_email"] == "sales@acme.com"


def test_currency_symbol_inferred_when_column_missing(norm):
    rec, errs = norm.normalize({"sku": "X-1", "name": "n", "price": "£100"})
    assert not errs and rec["price"] == 127.0 and rec["currency"] == "GBP"


def test_defaults_to_target_currency_and_unit(norm):
    rec, _ = norm.normalize({"sku": "X-1", "name": "n", "price": "5", "weight": "3"})
    assert rec["price"] == 5.0 and rec["currency"] == "USD"
    assert rec["weight"] == 3.0 and rec["weight_unit"] == "kg"


def test_unsupported_currency_and_unit_are_errors(norm):
    _, errs = norm.normalize({"price": "5", "currency": "XYZ", "weight": "1", "weight_unit": "parsec"})
    assert {(e.field, e.code) for e in errs} == {("price", "unsupported_currency"), ("weight", "unsupported_unit")}


def test_empty_strings_become_none(norm):
    rec, errs = norm.normalize({"sku": "X-1", "name": "n", "brand": "   ", "rating": ""})
    assert errs == [] and rec["brand"] is None and rec["rating"] is None


def test_input_not_mutated(norm):
    raw = {"price": "5"}
    norm.normalize(raw)
    assert raw == {"price": "5"}
