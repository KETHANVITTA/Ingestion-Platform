"""map -> normalise -> validate for a single raw record. Pure: no I/O."""

from dataclasses import dataclass, field
from typing import Any

from app.canonical import CanonicalSchema
from app.pipeline.mapping import Rule, apply_mapping
from app.pipeline.normalize import Normalizer
from app.pipeline.validation import ValidationIssue, Validator


@dataclass
class ProcessResult:
    canonical: dict[str, Any] | None = None
    errors: list[dict[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class RecordPipeline:
    def __init__(self, schema: CanonicalSchema, rules: list[Rule], auto_map: bool = True):
        self.schema = schema
        self.rules = rules
        self.auto_map = auto_map
        self.normalizer = Normalizer(schema)
        self.validator = Validator(schema)

    def process(self, raw: Any) -> ProcessResult:
        if not isinstance(raw, dict):
            return ProcessResult(errors=[ValidationIssue("_record", "type", "record must be an object").to_dict()])
        if "__unparseable__" in raw:  # JSONL line that was not valid JSON (see readers.py)
            return ProcessResult(
                errors=[ValidationIssue("_record", "parse", f"invalid JSON: {raw.get('__error__')}").to_dict()]
            )
        mapped = apply_mapping(raw, self.rules, self.schema.names, self.auto_map)
        canonical, norm_errors = self.normalizer.normalize(mapped)
        issues = [ValidationIssue(e.field or "_record", e.code, e.message) for e in norm_errors]
        failed_fields = {i.field for i in issues}
        # constraint checks only make sense for fields that parsed
        issues += [i for i in self.validator.validate(canonical) if i.field not in failed_fields]
        if issues:
            return ProcessResult(errors=[i.to_dict() for i in issues])
        return ProcessResult(canonical=canonical)
