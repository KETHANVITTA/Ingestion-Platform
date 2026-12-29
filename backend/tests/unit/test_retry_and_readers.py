import json
import random

import pytest
from openpyxl import Workbook

from app.config import Settings
from app.pipeline.readers import UnsupportedFormat, chunked, count_records, detect_format, iter_records
from app.retry import backoff_seconds


def test_xlsx_reader_uses_first_worksheet(tmp_path):
    p = tmp_path / "a.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["sku", "name", "price"])
    sheet.append(["A1", "Widget", 12.5])
    sheet.append(["A2", "Gadget", 19])
    workbook.save(p)

    assert list(iter_records(p, "xlsx")) == [
        (1, {"sku": "A1", "name": "Widget", "price": 12.5}),
        (2, {"sku": "A2", "name": "Gadget", "price": 19}),
    ]
    assert count_records(p, "xlsx") == 2

S = Settings(backoff_base_seconds=5, backoff_factor=2, backoff_max_seconds=100, backoff_jitter=0.0)


def test_backoff_is_exponential_then_capped():
    assert [backoff_seconds(n, S) for n in (1, 2, 3, 4, 5, 6)] == [5, 10, 20, 40, 80, 100]


def test_backoff_jitter_stays_within_bounds():
    s = Settings(backoff_base_seconds=10, backoff_factor=2, backoff_max_seconds=1000, backoff_jitter=0.2)
    rng = random.Random(1)
    vals = [backoff_seconds(3, s, rng) for _ in range(200)]
    assert all(32 <= v <= 48 for v in vals) and len(set(vals)) > 50


# ------------------------------------------------------------------ readers
def test_detect_format():
    assert (
        detect_format("a.CSV") == "csv"
        and detect_format("a.ndjson") == "jsonl"
        and detect_format("x.json") == "json"
        and detect_format("x.xlsx") == "xlsx"
    )
    with pytest.raises(UnsupportedFormat):
        detect_format("a.xls")


def test_csv_reader_handles_quotes_bom_and_multiline(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes('\ufeffsku,name\nA1,"Widget, large"\nA2,"two\nlines"\n'.encode())
    assert list(iter_records(p, "csv")) == [
        (1, {"sku": "A1", "name": "Widget, large"}),
        (2, {"sku": "A2", "name": "two\nlines"}),
    ]
    assert count_records(p, "csv") == 2


def test_json_array_is_streamed_and_floats_are_not_decimals(tmp_path):
    p = tmp_path / "a.json"
    p.write_text(json.dumps([{"price": 1.5, "n": 2}, {"price": 3.25}]))
    rows = list(iter_records(p, "json"))
    assert rows == [(1, {"price": 1.5, "n": 2}), (2, {"price": 3.25})]
    assert isinstance(rows[0][1]["price"], float)


def test_jsonl_skips_blank_lines_and_flags_bad_lines(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n\n{broken\n{"a":3}\n')
    rows = list(iter_records(p, "jsonl"))
    assert [r for r, _ in rows] == [1, 2, 3]
    assert "__unparseable__" in rows[1][1]
    assert count_records(p, "jsonl") == 3


def test_resume_with_skip(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("a\n" + "\n".join(str(i) for i in range(10)) + "\n")
    assert [r for r, _ in iter_records(p, "csv", skip=7)] == [8, 9, 10]


def test_chunked():
    out = list(chunked(iter([(i, i) for i in range(7)]), 3))
    assert [len(c) for c in out] == [3, 3, 1]
