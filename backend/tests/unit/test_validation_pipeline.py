import pytest

from app.canonical import get_schema
from app.pipeline.mapping import Rule, apply_mapping, get_path
from app.pipeline.record_pipeline import RecordPipeline
from app.pipeline.validation import Validator


@pytest.fixture(scope="module")
def schema():
    return get_schema()


GOOD = {"sku": "AB-100", "name": "Widget", "price": "9.99"}


def codes(result):
    return {(e["field"], e["code"]) for e in result.errors}


def test_valid_record_passes(schema):
    res = RecordPipeline(schema, []).process(GOOD)
    assert res.ok and res.canonical["price"] == 9.99


def test_required_fields(schema):
    res = RecordPipeline(schema, []).process({"name": "Widget"})
    assert ("sku", "required") in codes(res) and ("price", "required") in codes(res)


@pytest.mark.parametrize(
    "patch,expected",
    [
        ({"sku": "a b"}, ("sku", "pattern")),
        ({"sku": "AB"}, ("sku", "pattern")),
        ({"name": "x"}, ("name", "min_length")),
        ({"name": "x" * 201}, ("name", "max_length")),
        ({"price": "-1"}, ("price", "min")),
        ({"price": "2000000"}, ("price", "max")),
        ({"price": "free"}, ("price", "type")),
        ({"rating": "6"}, ("rating", "max")),
        ({"release_date": "1901-01-01"}, ("release_date", "min")),
        ({"release_date": "someday"}, ("release_date", "type")),
        ({"supplier_email": "nope"}, ("supplier_email", "format")),
        ({"url": "ftp://x.com"}, ("url", "format")),
        ({"currency": "EURO1"}, ("currency", "format")),
        ({"stock_quantity": "1.5"}, ("stock_quantity", "type")),
        ({"in_stock": "perhaps"}, ("in_stock", "type")),
        ({"tags": ",".join(f"t{i}" for i in range(21))}, ("tags", "max_items")),
    ],
)
def test_constraint_violations(schema, patch, expected):
    res = RecordPipeline(schema, []).process({**GOOD, **patch})
    assert not res.ok
    assert expected in codes(res)


def test_all_errors_are_reported_together(schema):
    res = RecordPipeline(schema, []).process({"sku": "!", "name": "", "price": "abc", "rating": "9"})
    assert len(res.errors) >= 4
    assert all({"field", "code", "message"} <= e.keys() for e in res.errors)


def test_non_object_record_is_rejected(schema):
    assert codes(RecordPipeline(schema, []).process("just a string")) == {("_record", "type")}


def test_unparseable_jsonl_line(schema):
    res = RecordPipeline(schema, []).process({"__unparseable__": "{bad", "__error__": "Expecting value"})
    assert codes(res) == {("_record", "parse")}


def test_validator_directly(schema):
    assert Validator(schema).validate({"sku": "AB-1", "name": "ok", "price": 1.0}) == []


# ------------------------------------------------------------------ mapping
def test_get_path_nested_lists_and_case_insensitive():
    obj = {"a": {"b": [{"c": 1}, {"c": 2}]}, "Name": "x"}
    assert get_path(obj, "a.b.1.c") == 2
    assert get_path(obj, "a.b.5.c") is None
    assert get_path(obj, "name") == "x"
    assert get_path(obj, "a.zzz") is None


def test_mapping_rules_defaults_transforms_and_constants():
    rules = [
        Rule("sku", "Item Code", transforms=["trim", "upper"]),
        Rule("name", "title"),
        Rule("currency", None, default="EUR"),  # constant
        Rule("brand", "maker", default="Unknown"),  # default when missing/empty
    ]
    out = apply_mapping({"Item Code": " ab1 ", "title": "T", "maker": ""}, rules, ["sku", "name", "currency", "brand"])
    assert out == {"sku": "AB1", "name": "T", "currency": "EUR", "brand": "Unknown"}


def test_auto_map_same_name_can_be_disabled():
    raw = {"sku": "A", "name": "B"}
    names = ["sku", "name"]
    assert apply_mapping(raw, [], names, auto_map=True) == {"sku": "A", "name": "B"}
    assert apply_mapping(raw, [], names, auto_map=False) == {}


def test_end_to_end_mapping_of_nested_supplier_record(schema):
    rules = [
        Rule("sku", "id"),
        Rule("name", "product.title"),
        Rule("price", "pricing.amount"),
        Rule("currency", "pricing.ccy"),
        Rule("weight", "dims.weight_g"),
        Rule("weight_unit", None, default="g"),
    ]
    res = RecordPipeline(schema, rules, auto_map=False).process(
        {"id": "z-9", "product": {"title": "Zed"}, "pricing": {"amount": 100, "ccy": "EUR"}, "dims": {"weight_g": 500}}
    )
    assert res.ok, res.errors
    assert res.canonical["price"] == 108.0 and res.canonical["weight"] == 0.5
