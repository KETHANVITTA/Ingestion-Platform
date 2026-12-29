"""Value normalisation: turns loosely-typed source values into canonical, typed values.

Responsibilities: trimming / case, number and boolean parsing, ISO-8601 dates, currency and
unit conversion. A value that cannot be interpreted raises `NormalizationError`, which the
pipeline turns into a validation issue on the record (the record is rejected, never dropped).
Constraint checks (ranges, lengths, patterns, required) live in `validation.py`.
"""

import math
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from dateutil import parser as dateparser

from app.canonical import CanonicalSchema, FieldSpec
from app.pipeline import units


class NormalizationError(Exception):
    def __init__(self, code: str, message: str, field: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field


# ----------------------------------------------------------------------- strings


def _title(s: str) -> str:
    return " ".join(w[:1].upper() + w[1:].lower() for w in s.split(" "))


STRING_OPS = {
    "trim": str.strip,
    "collapse_whitespace": lambda s: re.sub(r"\s+", " ", s),
    "lower": str.lower,
    "upper": str.upper,
    "title": _title,
}


def apply_string_ops(value: str, ops: list[str]) -> str:
    for op in ops:
        fn = STRING_OPS.get(op)
        if fn is None:
            raise ValueError(f"unknown string operation '{op}'")
        value = fn(value)
    return value


def clean_str(value: Any, ops: list[str] | None = None) -> str | None:
    """Stringify, trim, apply ops. Empty strings become None."""
    if value is None:
        return None
    s = value if isinstance(value, str) else str(value)
    s = s.strip()
    if not s:
        return None
    s = apply_string_ops(s, ops or [])
    return s or None


# ----------------------------------------------------------------------- numbers

_NUM_STRIP = re.compile(r"[^\d.,\-+]")
_SCI = re.compile(r"[+-]?\d+(\.\d+)?[eE][+-]?\d+")


def parse_number(value: Any) -> float:
    """Parse '1,299.00', '12,50', '1.299,00', '$5', 7, 3.5 into a float."""
    if isinstance(value, bool):
        raise NormalizationError("type", "expected a number, got a boolean")
    if isinstance(value, int | float | Decimal):
        f = float(value)
    else:
        s = str(value).strip()
        if not s:
            raise NormalizationError("type", "expected a number, got an empty value")
        if not _SCI.fullmatch(s):
            s = _NUM_STRIP.sub("", s)
        if not s or not re.search(r"\d", s):
            raise NormalizationError("type", f"'{value}' is not a number")
        if "," in s and "." in s:
            decimal = "," if s.rfind(",") > s.rfind(".") else "."
            thousands = "." if decimal == "," else ","
            s = s.replace(thousands, "").replace(decimal, ".")
        elif "," in s:
            parts = s.split(",")
            # "1,299" / "1,299,000" are thousands separators; "12,50" is a decimal comma
            s = s.replace(",", "") if len(parts) > 2 or len(parts[-1]) == 3 else s.replace(",", ".")
        try:
            f = float(Decimal(s))
        except (InvalidOperation, ValueError):
            raise NormalizationError("type", f"'{value}' is not a number") from None
    if math.isnan(f) or math.isinf(f):
        raise NormalizationError("type", "number must be finite")
    return f


def parse_int(value: Any) -> int:
    f = parse_number(value)
    if f != int(f):
        raise NormalizationError("type", f"'{value}' is not a whole number")
    return int(f)


_TRUE = {"true", "t", "yes", "y", "1", "in stock", "available"}
_FALSE = {"false", "f", "no", "n", "0", "out of stock", "unavailable"}


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float) and value in (0, 1):
        return bool(value)
    s = str(value).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise NormalizationError("type", f"'{value}' is not a boolean")


# ------------------------------------------------------------------------ dates


def parse_date(value: Any, dayfirst: bool = False) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if re.fullmatch(r"\d{9,10}", s):  # unix seconds
        return datetime.fromtimestamp(int(s), UTC).date()
    if re.fullmatch(r"\d{12,13}", s):  # unix millis
        return datetime.fromtimestamp(int(s) / 1000, UTC).date()
    try:
        return dateparser.parse(s, dayfirst=dayfirst).date()
    except (ValueError, OverflowError, TypeError):
        raise NormalizationError("type", f"'{value}' is not a recognisable date") from None


def parse_datetime(value: Any, dayfirst: bool = False) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        s = str(value).strip()
        try:
            dt = dateparser.parse(s, dayfirst=dayfirst)
        except (ValueError, OverflowError, TypeError):
            raise NormalizationError("type", f"'{value}' is not a recognisable datetime") from None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


# --------------------------------------------------------------------- currency


def currency_code(raw: Any) -> str | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s in units.CURRENCY_SYMBOLS:
        return units.CURRENCY_SYMBOLS[s]
    up = s.upper()
    return units.CURRENCY_ALIASES.get(up, up)


def _symbol_in(raw: Any) -> str | None:
    if isinstance(raw, str):
        for sym, code in units.CURRENCY_SYMBOLS.items():
            if sym in raw:
                return code
    return None


# --------------------------------------------------------------------- the main entry point


class Normalizer:
    def __init__(self, schema: CanonicalSchema, dayfirst: bool = False):
        self.schema = schema
        self.dayfirst = dayfirst

    def normalize(self, mapped: dict[str, Any]) -> tuple[dict[str, Any], list[NormalizationError]]:
        """Returns (canonical_record, errors). Each error carries the field in `.field`."""
        out: dict[str, Any] = {}
        errors: list[NormalizationError] = []
        mapped = dict(mapped)  # never mutate the caller's record
        for spec in self.schema.fields:
            if spec.computed:
                continue
            raw = mapped.get(spec.name)
            try:
                value = self._normalize_field(spec, raw, mapped, out)
            except NormalizationError as e:
                e.field = spec.name
                errors.append(e)
                value = None
            if value is not None or spec.name not in out:
                out[spec.name] = value
        for spec in self.schema.fields:
            out.setdefault(spec.name, None)
        return out, errors

    # ------------------------------------------------------------------ per type
    def _normalize_field(self, spec: FieldSpec, raw: Any, mapped: dict, out: dict) -> Any:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            if spec.type == "money":
                out[spec.original_field] = None  # type: ignore[index]
            return None
        t = spec.type
        if t in ("string", "email", "url"):
            ops = list(spec.normalize) + (["lower"] if t == "email" and "lower" not in spec.normalize else [])
            return clean_str(raw, ops)
        if t == "integer":
            return parse_int(raw)
        if t == "float":
            return parse_number(raw)
        if t == "boolean":
            return parse_bool(raw)
        if t == "date":
            return parse_date(raw, self.dayfirst).isoformat()
        if t == "datetime":
            return parse_datetime(raw, self.dayfirst).isoformat()
        if t == "currency_code":
            return currency_code(raw)
        if t == "money":
            return self._money(spec, raw, mapped, out)
        if t == "quantity":
            return self._quantity(spec, raw, mapped, out)
        if t == "list":
            return self._list(spec, raw)
        raise NormalizationError("type", f"unsupported field type {t}")  # pragma: no cover

    def _money(self, spec: FieldSpec, raw: Any, mapped: dict, out: dict) -> float:
        amount = parse_number(raw)
        source_ccy = currency_code(mapped.get(spec.currency_field)) or _symbol_in(raw)
        source_ccy = source_ccy or spec.target_currency
        rates = self.schema.currency_rates_to_usd
        target = spec.target_currency
        if source_ccy not in rates or target not in rates:
            raise NormalizationError("unsupported_currency", f"no exchange rate for '{source_ccy}'")
        if spec.original_field:
            out[spec.original_field] = round(amount, 2)
        # keep canonical `currency` in sync when the source did not provide it
        if spec.currency_field and not mapped.get(spec.currency_field):
            mapped[spec.currency_field] = source_ccy
        return round(amount * rates[source_ccy] / rates[target], 2)

    def _quantity(self, spec: FieldSpec, raw: Any, mapped: dict, out: dict) -> float:
        amount = parse_number(raw)
        unit_raw = clean_str(mapped.get(spec.unit_field))
        unit = units.canonical_unit(unit_raw) if unit_raw else (spec.default_unit or spec.target_unit)
        try:
            value = units.convert(amount, unit, spec.target_unit)  # type: ignore[arg-type]
        except ValueError:
            raise NormalizationError(
                "unsupported_unit", f"cannot convert unit '{unit}' to '{spec.target_unit}'"
            ) from None
        if spec.unit_field and not unit_raw:
            mapped[spec.unit_field] = unit
        return round(value, 4)

    def _list(self, spec: FieldSpec, raw: Any) -> list[str] | None:
        items = re.split(r"[,;|]", raw) if isinstance(raw, str) else raw
        if not isinstance(items, list | tuple):
            raise NormalizationError("type", "expected a list or a delimited string")
        seen: list[str] = []
        for it in items:
            s = clean_str(it, spec.normalize)
            if s and s not in seen:
                seen.append(s)
        return seen or None
