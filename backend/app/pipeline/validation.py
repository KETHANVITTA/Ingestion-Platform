"""Schema validation of normalised records: required, formats, lengths, enums, ranges."""

import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any
from urllib.parse import urlparse

from app.canonical import CanonicalSchema, FieldSpec

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
CCY_RE = re.compile(r"^[A-Z]{3}$")


@dataclass
class ValidationIssue:
    field: str
    code: str  # required | type | format | pattern | enum | min | max | min_length | max_length | max_items | ...
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class Validator:
    def __init__(self, schema: CanonicalSchema):
        self.schema = schema
        self._patterns = {f.name: re.compile(f.pattern) for f in schema.fields if f.pattern}

    def validate(self, record: dict[str, Any]) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for spec in self.schema.fields:
            value = record.get(spec.name)
            if value is None:
                if spec.required:
                    issues.append(ValidationIssue(spec.name, "required", f"'{spec.name}' is required"))
                continue
            issues.extend(self._check(spec, value))
        return issues

    # ------------------------------------------------------------------
    def _check(self, spec: FieldSpec, value: Any) -> list[ValidationIssue]:
        n = spec.name
        out: list[ValidationIssue] = []

        def add(code: str, msg: str) -> None:
            out.append(ValidationIssue(n, code, msg))

        t = spec.type
        if t in ("string", "email", "url", "currency_code"):
            s = str(value)
            if spec.min_length is not None and len(s) < spec.min_length:
                add("min_length", f"'{n}' must be at least {spec.min_length} characters")
            if spec.max_length is not None and len(s) > spec.max_length:
                add("max_length", f"'{n}' must be at most {spec.max_length} characters")
            if n in self._patterns and not self._patterns[n].search(s):
                add("pattern", f"'{n}' has an invalid format (expected {spec.pattern})")
            if spec.enum is not None and s not in spec.enum:
                add("enum", f"'{n}' must be one of {spec.enum}")
            if t == "email" and not EMAIL_RE.match(s):
                add("format", f"'{n}' is not a valid email address")
            if t == "url":
                u = urlparse(s)
                if u.scheme not in ("http", "https") or not u.netloc:
                    add("format", f"'{n}' must be an http(s) URL")
            if t == "currency_code" and not CCY_RE.match(s):
                add("format", f"'{n}' must be a 3-letter ISO 4217 code")
        elif t in ("integer", "float", "money", "quantity"):
            if spec.min is not None and value < float(spec.min):
                add("min", f"'{n}' must be >= {spec.min}")
            if spec.max is not None and value > float(spec.max):
                add("max", f"'{n}' must be <= {spec.max}")
        elif t == "date":
            d = date.fromisoformat(value)
            if spec.min is not None and d < date.fromisoformat(str(spec.min)):
                add("min", f"'{n}' must be on or after {spec.min}")
            if spec.max is not None and d > date.fromisoformat(str(spec.max)):
                add("max", f"'{n}' must be on or before {spec.max}")
        elif t == "list" and spec.max_items is not None and len(value) > spec.max_items:
            add("max_items", f"'{n}' may contain at most {spec.max_items} items")
        return out
