"""Duplicate detection (exact + fuzzy) and the skip / merge / overwrite policies. Pure logic.

Matching
--------
* exact:  records with the same normalised values for `exact_keys` share a `dedupe_key`
          (sha1 of "field=value|field=value"). Any missing key value => no exact key.
* fuzzy:  records are first *blocked* (same `block_key`) so we never compare everything with
          everything, then compared with rapidfuzz token_sort_ratio, averaged over `fields`
          (halved when numeric tokens such as model numbers differ).
          A pair at or above `threshold` (0-100) is a duplicate.
Exact matches always win over fuzzy matches.
"""

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from rapidfuzz import fuzz

Policy = Literal["skip", "merge", "overwrite"]
MergePrefer = Literal["incoming", "existing"]


class FuzzyConfig(BaseModel):
    fields: list[str]
    threshold: float = Field(default=90, ge=0, le=100)
    block_on: list[str] = Field(default_factory=list)  # empty => first `prefix_len` chars of fields[0]
    prefix_len: int = Field(default=3, ge=1, le=20)

    @model_validator(mode="after")
    def _nonempty(self) -> "FuzzyConfig":
        if not self.fields:
            raise ValueError("fuzzy.fields must not be empty")
        return self


class DedupeConfig(BaseModel):
    exact_keys: list[str] = Field(default_factory=list)
    fuzzy: FuzzyConfig | None = None
    merge_prefer: MergePrefer = "incoming"


# ----------------------------------------------------------------------------- keys


def _norm(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        value = ",".join(sorted(str(v) for v in value))
    s = re.sub(r"\s+", " ", str(value).strip().lower())
    return s or None


def _fuzzy_text(value: Any) -> str | None:
    s = _norm(value)
    return re.sub(r"[^\w]+", " ", s).strip() if s else None


def _sha(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8"), usedforsecurity=False).hexdigest()


def exact_key(cfg: DedupeConfig, rec: dict[str, Any]) -> str | None:
    if not cfg.exact_keys:
        return None
    parts = []
    for f in cfg.exact_keys:
        v = _norm(rec.get(f))
        if v is None:
            return None
        parts.append(f"{f}={v}")
    return _sha("|".join(parts))


def block_key(cfg: DedupeConfig, rec: dict[str, Any]) -> str | None:
    fz = cfg.fuzzy
    if fz is None:
        return None
    if fz.block_on:
        vals = [f"{f}={_norm(rec.get(f)) or '~'}" for f in fz.block_on]
        return _sha("b:" + "|".join(vals))
    text = _fuzzy_text(rec.get(fz.fields[0]))
    return _sha(f"p{fz.prefix_len}:{text[: fz.prefix_len]}") if text else None


NUMERIC_MISMATCH_PENALTY = 0.5


def _numeric_tokens(text: str) -> set[str]:
    return {t for t in text.split() if any(c.isdigit() for c in t)}


def _field_similarity(ta: str, tb: str) -> float:
    score = fuzz.token_sort_ratio(ta, tb)
    # "Widget 3000" and "Widget 3001" are *different products* despite a 95% string match:
    # when the numeric tokens (model numbers, sizes) disagree, the score is halved.
    if _numeric_tokens(ta) != _numeric_tokens(tb):
        score *= NUMERIC_MISMATCH_PENALTY
    return score


def similarity(cfg: DedupeConfig, a: dict[str, Any], b: dict[str, Any]) -> float:
    """Mean similarity (0-100) across fuzzy fields where both sides have a value.
    Per field: rapidfuzz token_sort_ratio on normalised text, halved if the numeric tokens differ."""
    if cfg.fuzzy is None:
        return 0.0
    scores = []
    for f in cfg.fuzzy.fields:
        ta, tb = _fuzzy_text(a.get(f)), _fuzzy_text(b.get(f))
        if ta and tb:
            scores.append(_field_similarity(ta, tb))
    return sum(scores) / len(scores) if scores else 0.0


# --------------------------------------------------------------------------- matching


@dataclass
class Candidate:
    record_id: str
    canonical: dict[str, Any]
    dedupe_key: str | None
    block_key: str | None


@dataclass
class Match:
    record_id: str
    match_type: Literal["exact", "fuzzy"]
    score: float


class DedupeIndex:
    """In-memory index over existing records + records created so far in the current chunk."""

    def __init__(self, cfg: DedupeConfig):
        self.cfg = cfg
        self._by_key: dict[str, Candidate] = {}
        self._by_block: dict[str, dict[str, Candidate]] = {}
        self._by_id: dict[str, Candidate] = {}

    def add(self, cand: Candidate) -> None:
        old = self._by_id.get(cand.record_id)
        if old is not None:
            self._remove(old)
        self._by_id[cand.record_id] = cand
        if cand.dedupe_key:
            self._by_key[cand.dedupe_key] = cand
        if cand.block_key:
            self._by_block.setdefault(cand.block_key, {})[cand.record_id] = cand

    def _remove(self, cand: Candidate) -> None:
        if cand.dedupe_key and self._by_key.get(cand.dedupe_key) is cand:
            del self._by_key[cand.dedupe_key]
        if cand.block_key:
            self._by_block.get(cand.block_key, {}).pop(cand.record_id, None)

    def find(self, canonical: dict[str, Any], dkey: str | None, bkey: str | None) -> Match | None:
        if dkey and dkey in self._by_key:
            return Match(self._by_key[dkey].record_id, "exact", 100.0)
        if self.cfg.fuzzy and bkey:
            best: Match | None = None
            for cand in self._by_block.get(bkey, {}).values():
                score = similarity(self.cfg, canonical, cand.canonical)
                if score >= self.cfg.fuzzy.threshold and (best is None or score > best.score):
                    best = Match(cand.record_id, "fuzzy", round(score, 2))
            return best
        return None


# ---------------------------------------------------------------------------- policies


@dataclass
class Resolution:
    action: Literal["skipped", "merged", "overwritten"]
    canonical: dict[str, Any]
    changed_fields: list[str]


def merge_records(existing: dict[str, Any], incoming: dict[str, Any], prefer: MergePrefer) -> dict[str, Any]:
    """Field-wise merge. Empty values never erase data. Lists are unioned.

    prefer="incoming": conflicting non-empty values take the incoming value.
    prefer="existing": conflicting non-empty values keep the existing value (only gaps are filled).
    """
    out = dict(existing)
    for k, new in incoming.items():
        old = existing.get(k)
        if new is None:
            continue
        if old is None:
            out[k] = new
        elif isinstance(old, list) and isinstance(new, list):
            out[k] = old + [x for x in new if x not in old]
        elif prefer == "incoming":
            out[k] = new
    return out


def resolve_duplicate(
    policy: Policy, existing: dict[str, Any], incoming: dict[str, Any], prefer: MergePrefer = "incoming"
) -> Resolution:
    if policy == "skip":
        return Resolution("skipped", existing, [])
    result = incoming if policy == "overwrite" else merge_records(existing, incoming, prefer)
    changed = sorted(k for k in set(existing) | set(result) if existing.get(k) != result.get(k))
    if not changed:  # idempotent re-ingestion: nothing to write
        return Resolution("skipped", existing, [])
    return Resolution("merged" if policy == "merge" else "overwritten", result, changed)
