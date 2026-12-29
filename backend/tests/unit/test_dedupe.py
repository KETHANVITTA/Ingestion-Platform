import pytest

from app.pipeline.dedupe import (
    Candidate,
    DedupeConfig,
    DedupeIndex,
    FuzzyConfig,
    block_key,
    exact_key,
    merge_records,
    resolve_duplicate,
    similarity,
)

CFG = DedupeConfig(exact_keys=["sku"], fuzzy=FuzzyConfig(fields=["name"], threshold=88, block_on=["brand"]))


def rec(**kw):
    return {"sku": None, "name": None, "brand": None, **kw}


def test_exact_key_is_case_and_whitespace_insensitive():
    assert exact_key(CFG, rec(sku=" ab-1 ")) == exact_key(CFG, rec(sku="AB-1"))
    assert exact_key(CFG, rec(sku="AB-1")) != exact_key(CFG, rec(sku="AB-2"))


def test_missing_key_value_means_no_exact_key():
    assert exact_key(CFG, rec()) is None
    assert exact_key(DedupeConfig(), rec(sku="A")) is None


def test_composite_keys():
    cfg = DedupeConfig(exact_keys=["brand", "name"])
    assert exact_key(cfg, rec(brand="A", name="B")) != exact_key(cfg, rec(brand="B", name="A"))
    assert exact_key(cfg, rec(brand="A")) is None


def test_block_key_by_field_and_by_prefix():
    assert block_key(CFG, rec(brand="Acme")) == block_key(CFG, rec(brand=" ACME "))
    prefix_cfg = DedupeConfig(fuzzy=FuzzyConfig(fields=["name"], prefix_len=3))
    assert block_key(prefix_cfg, rec(name="Acme Widget")) == block_key(prefix_cfg, rec(name="ACME widget!"))
    assert block_key(prefix_cfg, rec(name="Zed")) != block_key(prefix_cfg, rec(name="Acme"))
    assert block_key(DedupeConfig(), rec(name="x")) is None


@pytest.mark.parametrize(
    "a,b,min_score",
    [
        ("Acme Widget 3000", "ACME Widget-3000", 99),
        ("Acme Widget 3000", "3000 Widget Acme", 99),  # token order does not matter
        ("Acme Wireless Mouse", "Acme Wirelss Mouse", 90),  # typo
    ],
)
def test_similarity_close_names(a, b, min_score):
    assert similarity(CFG, rec(name=a), rec(name=b)) >= min_score


def test_similarity_distinct_names_is_low():
    assert similarity(CFG, rec(name="Acme Widget"), rec(name="Garden Hose 50ft")) < 50


@pytest.mark.parametrize(
    "a,b",
    [
        ("Acme Widget 3000", "Acme Widget 3001"),
        ("Item number 100", "Item number 101"),
        ("Cable 2m", "Cable 5m"),
    ],
)
def test_names_differing_only_by_model_number_are_not_duplicates(a, b):
    assert similarity(CFG, rec(name=a), rec(name=b)) < CFG.fuzzy.threshold


def test_similarity_ignores_fields_missing_on_either_side():
    assert similarity(CFG, rec(name="x"), rec()) == 0.0


def make_index(*cands):
    idx = DedupeIndex(CFG)
    for rid, r in cands:
        idx.add(Candidate(rid, r, exact_key(CFG, r), block_key(CFG, r)))
    return idx


def test_exact_match_wins_over_fuzzy():
    existing = rec(sku="A-1", name="Acme Widget", brand="Acme")
    other = rec(sku="B-2", name="Acme Widget Pro", brand="Acme")
    idx = make_index(("1", existing), ("2", other))
    incoming = rec(sku="B-2", name="Acme Widget", brand="Acme")  # name equals #1 but SKU equals #2
    m = idx.find(incoming, exact_key(CFG, incoming), block_key(CFG, incoming))
    assert (m.record_id, m.match_type, m.score) == ("2", "exact", 100.0)


def test_fuzzy_match_within_block_only():
    idx = make_index(("1", rec(sku="A-1", name="Acme Widget 3000", brand="Acme")))
    near = rec(sku="Z-9", name="ACME Widget-3000", brand="Acme")
    m = idx.find(near, exact_key(CFG, near), block_key(CFG, near))
    assert m and m.match_type == "fuzzy" and m.record_id == "1"
    other_brand = rec(sku="Z-8", name="ACME Widget-3000", brand="Globex")  # different block -> never compared
    assert idx.find(other_brand, exact_key(CFG, other_brand), block_key(CFG, other_brand)) is None


def test_fuzzy_below_threshold_is_not_a_duplicate():
    idx = make_index(("1", rec(sku="A-1", name="Acme Widget 3000", brand="Acme")))
    different = rec(sku="Z-9", name="Acme Garden Hose", brand="Acme")
    assert idx.find(different, exact_key(CFG, different), block_key(CFG, different)) is None


def test_in_chunk_duplicates_are_found_after_add():
    idx = make_index()
    first = rec(sku="A-1", name="Widget", brand="Acme")
    assert idx.find(first, exact_key(CFG, first), block_key(CFG, first)) is None
    idx.add(Candidate("n1", first, exact_key(CFG, first), block_key(CFG, first)))
    assert idx.find(first, exact_key(CFG, first), block_key(CFG, first)).record_id == "n1"


def test_updating_a_candidate_replaces_its_old_keys():
    idx = make_index(("1", rec(sku="A-1", name="Widget", brand="Acme")))
    new = rec(sku="A-2", name="Widget", brand="Acme")
    idx.add(Candidate("1", new, exact_key(CFG, new), block_key(CFG, new)))
    old_probe = rec(sku="A-1", name="Something else entirely", brand="Zzz")
    assert idx.find(old_probe, exact_key(CFG, old_probe), block_key(CFG, old_probe)) is None


# ------------------------------------------------------------------ policies
EXISTING = {"sku": "A", "name": "Old", "price": 10.0, "brand": None, "tags": ["a"]}
INCOMING = {"sku": "A", "name": "New", "price": None, "brand": "Acme", "tags": ["a", "b"]}


def test_policy_skip_changes_nothing():
    r = resolve_duplicate("skip", EXISTING, INCOMING)
    assert r.action == "skipped" and r.canonical == EXISTING and r.changed_fields == []


def test_policy_overwrite_replaces_everything_including_with_nulls():
    r = resolve_duplicate("overwrite", EXISTING, INCOMING)
    assert r.action == "overwritten" and r.canonical == INCOMING
    assert r.changed_fields == ["brand", "name", "price", "tags"]


def test_policy_merge_prefer_incoming_never_erases_with_nulls_and_unions_lists():
    r = resolve_duplicate("merge", EXISTING, INCOMING, "incoming")
    assert r.action == "merged"
    assert r.canonical == {"sku": "A", "name": "New", "price": 10.0, "brand": "Acme", "tags": ["a", "b"]}


def test_policy_merge_prefer_existing_only_fills_gaps():
    r = resolve_duplicate("merge", EXISTING, INCOMING, "existing")
    assert r.canonical["name"] == "Old" and r.canonical["brand"] == "Acme" and r.canonical["price"] == 10.0


@pytest.mark.parametrize("policy", ["merge", "overwrite"])
def test_identical_reingest_is_a_noop(policy):
    r = resolve_duplicate(policy, EXISTING, dict(EXISTING))
    assert r.action == "skipped" and r.changed_fields == []


def test_merge_records_is_pure():
    before = dict(EXISTING)
    merge_records(EXISTING, INCOMING, "incoming")
    assert before == EXISTING


def test_fuzzy_config_validation():
    with pytest.raises(ValueError):
        FuzzyConfig(fields=[])
    with pytest.raises(ValueError):
        FuzzyConfig(fields=["a"], threshold=101)
