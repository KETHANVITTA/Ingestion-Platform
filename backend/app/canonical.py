"""The canonical (internal) schema: loaded from JSON, shared by validator, normaliser,
OpenSearch mapping builder and the UI (via GET /api/schema)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

FieldType = Literal[
    "string", "integer", "float", "boolean", "date", "datetime",
    "money", "currency_code", "quantity", "list", "url", "email",
]  # fmt: skip


class SearchOpts(BaseModel):
    fulltext: bool = False  # analysed text field (+ keyword sub-field for sorting)
    boost: float = 1.0
    keyword_boost: float | None = None  # exact-match boost for identifiers such as SKU
    facet: bool = False  # expose terms aggregation
    sortable: bool | None = None
    index: bool = True  # False => stored in _source only


class FieldSpec(BaseModel):
    name: str
    type: FieldType
    required: bool = False
    computed: bool = False  # filled by another field's normaliser, never mapped directly
    normalize: list[str] = Field(default_factory=list)
    min: float | str | None = None
    max: float | str | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    enum: list[Any] | None = None
    max_items: int | None = None
    item_type: str | None = None
    # money
    currency_field: str | None = None
    target_currency: str | None = None
    original_field: str | None = None
    # quantity
    unit_field: str | None = None
    target_unit: str | None = None
    default_unit: str | None = None
    description: str = ""
    search: SearchOpts = Field(default_factory=SearchOpts)

    @model_validator(mode="after")
    def _check(self) -> "FieldSpec":
        if self.type == "money" and not (self.target_currency and self.currency_field):
            raise ValueError(f"{self.name}: money fields need currency_field and target_currency")
        if self.type == "quantity" and not (self.unit_field and self.target_unit):
            raise ValueError(f"{self.name}: quantity fields need unit_field and target_unit")
        return self


class CanonicalSchema(BaseModel):
    name: str
    version: int
    description: str = ""
    currency_rates_to_usd: dict[str, float] = Field(default_factory=dict)
    fields: list[FieldSpec]

    @property
    def field_map(self) -> dict[str, FieldSpec]:
        return {f.name: f for f in self.fields}

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.fields]

    @model_validator(mode="after")
    def _unique(self) -> "CanonicalSchema":
        names = self.names
        if len(names) != len(set(names)):
            raise ValueError("duplicate field names in canonical schema")
        reserved = {"record_id", "source_id", "version", "created_at", "updated_at"}
        for n in names:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", n) or n in reserved:
                raise ValueError(f"invalid or reserved field name '{n}'")
        known = set(names)
        for f in self.fields:
            for ref in (f.currency_field, f.original_field, f.unit_field):
                if ref and ref not in known:
                    raise ValueError(f"{f.name}: references unknown field '{ref}'")
        return self


def load_schema(path: str | Path) -> CanonicalSchema:
    return CanonicalSchema.model_validate_json(Path(path).read_text(encoding="utf-8"))


@lru_cache
def get_schema() -> CanonicalSchema:
    from app.config import get_settings

    return load_schema(get_settings().canonical_schema_path)
