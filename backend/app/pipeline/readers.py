"""Streaming readers for uploaded files. Nothing is ever loaded fully into memory.

Formats: csv (header row required), xlsx (first worksheet), json (top-level array, streamed with ijson), jsonl / ndjson.
`iter_records` yields (row_number, raw_record) where row_number is 1-based.
"""

import csv
import json
from datetime import date, datetime
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import ijson
from openpyxl import load_workbook

csv.field_size_limit(10 * 1024 * 1024)

FORMATS_BY_EXT = {".csv": "csv", ".xlsx": "xlsx", ".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl"}


class UnsupportedFormat(ValueError):
    pass


def detect_format(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext not in FORMATS_BY_EXT:
        raise UnsupportedFormat(f"unsupported file type '{ext}' (use .csv, .xlsx, .json, .jsonl)")
    return FORMATS_BY_EXT[ext]


def _json_default(o: Any) -> Any:
    return float(o)  # ijson yields Decimal for non-integers


def iter_records(path: str | Path, fmt: str, skip: int = 0) -> Iterator[tuple[int, Any]]:
    """Yield (row_number, record). `skip` drops the first N rows (used to resume from a checkpoint)."""
    it = _iter(path, fmt)
    for row, rec in it:
        if row > skip:
            yield row, rec


def _iter(path: str | Path, fmt: str) -> Iterator[tuple[int, Any]]:
    if fmt == "csv":
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            for i, row in enumerate(reader, start=1):
                row.pop(None, None)  # type: ignore[call-overload]  # extra cells beyond header
                yield i, row
    elif fmt == "xlsx":
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            worksheet = workbook.active
            if worksheet is None:
                return
            rows = worksheet.iter_rows(values_only=True)
            headers = next(rows, None)
            if headers is None:
                return
            names = [str(value).strip() if value is not None else "" for value in headers]
            row_number = 0
            for values in rows:
                if not any(value is not None for value in values):
                    continue
                row_number += 1
                record = {}
                for name, value in zip(names, values):
                    if not name:
                        continue
                    if isinstance(value, (datetime, date)):
                        record[name] = value.isoformat()
                    else:
                        record[name] = value
                yield row_number, record
        finally:
            workbook.close()
    elif fmt == "jsonl":
        with open(path, encoding="utf-8-sig") as fh:
            row = 0
            for line in fh:
                if not line.strip():
                    continue
                row += 1
                try:
                    yield row, json.loads(line)
                except json.JSONDecodeError as e:
                    yield row, {"__unparseable__": line[:500], "__error__": str(e)}
    elif fmt == "json":
        with open(path, "rb") as fh:
            for i, item in enumerate(ijson.items(fh, "item", use_float=True), start=1):
                yield i, item
    else:
        raise UnsupportedFormat(fmt)


def count_records(path: str | Path, fmt: str) -> int:
    """One cheap pre-pass so progress can be reported as a percentage."""
    if fmt == "jsonl":
        with open(path, "rb") as fh:
            return sum(1 for line in fh if line.strip())
    return sum(1 for _ in _iter(path, fmt))


def chunked(it: Iterator[tuple[int, Any]], size: int) -> Iterator[list[tuple[int, Any]]]:
    buf: list[tuple[int, Any]] = []
    for item in it:
        buf.append(item)
        if len(buf) >= size:
            yield buf
            buf = []
    if buf:
        yield buf
