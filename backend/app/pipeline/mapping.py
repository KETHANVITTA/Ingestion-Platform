"""Configurable mapping rules: source field (dot path) -> canonical field."""

from dataclasses import dataclass, field
from typing import Any

from app.pipeline.normalize import apply_string_ops


@dataclass
class Rule:
    target_field: str
    source_path: str | None = None  # None => constant `default`
    default: Any = None
    transforms: list[str] = field(default_factory=list)


_MISSING = object()


def get_path(obj: Any, path: str) -> Any:
    """Resolve 'a.b.0.c' against nested dicts / lists. Returns None when anything is missing."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            if part in cur:
                cur = cur[part]
            else:  # tolerate header case differences such as "SKU" vs "sku"
                lowered = {str(k).lower(): v for k, v in cur.items()}
                cur = lowered.get(part.lower(), _MISSING)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
        if cur is _MISSING:
            return None
    return cur


def apply_mapping(
    raw: dict[str, Any], rules: list[Rule], canonical_names: list[str], auto_map: bool = True
) -> dict[str, Any]:
    """Build a (not yet normalised) record keyed by canonical field names."""
    out: dict[str, Any] = {}
    targeted: set[str] = set()
    for rule in rules:
        targeted.add(rule.target_field)
        value = get_path(raw, rule.source_path) if rule.source_path else None
        if value is None or (isinstance(value, str) and not value.strip()):
            value = rule.default
        if isinstance(value, str) and rule.transforms:
            value = apply_string_ops(value, rule.transforms)
        out[rule.target_field] = value
    if auto_map:
        lowered = {str(k).lower(): v for k, v in raw.items()}
        for name in canonical_names:
            if name not in targeted and name.lower() in lowered:
                out[name] = lowered[name.lower()]
    return out
