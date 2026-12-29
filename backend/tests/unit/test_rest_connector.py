import httpx
import pytest

from app.connectors.rest import ApiConfig, ApiFetchError, iter_api_records, resolve_headers


def client_for(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def cfg(**kw):
    base = {"url": "https://api.test/items", "rate_limit": {"backoff_base_seconds": 0.5, "max_retries": 3}}
    base.update(kw)
    return ApiConfig.model_validate(base)


def collect(c, handler, **kw):
    sleeps = []
    out = list(iter_api_records(c, client=client_for(handler), sleep=sleeps.append, **kw))
    return out, sleeps


def test_page_number_pagination_with_records_path_and_headers():
    seen = []

    def handler(req: httpx.Request):
        seen.append((dict(req.url.params), req.headers.get("x-api-key")))
        page = int(req.url.params["page"])
        data = [{"id": i} for i in range((page - 1) * 2, min(page * 2, 5))]
        return httpx.Response(200, json={"data": {"items": data}})

    c = cfg(
        headers={"X-API-Key": "k1"},
        records_path="data.items",
        pagination={"type": "page", "page_size": 2, "size_param": "per_page"},
        query_params={"category": "tools"},
    )
    out, _ = collect(c, handler)
    assert [r["id"] for r in out] == [0, 1, 2, 3, 4]
    assert [p["page"] for p, _ in seen] == ["1", "2", "3"]
    assert all(p["category"] == "tools" and p["per_page"] == "2" for p, _ in seen)
    assert all(k == "k1" for _, k in seen)


def test_offset_pagination():
    def handler(req):
        off, lim = int(req.url.params["offset"]), int(req.url.params["limit"])
        return httpx.Response(200, json=[{"i": i} for i in range(off, min(off + lim, 7))])

    out, _ = collect(cfg(pagination={"type": "offset", "page_size": 3}), handler)
    assert [r["i"] for r in out] == list(range(7))


def test_cursor_pagination():
    pages = {None: ({"rows": [1, 2], "next_cursor": "abc"}), "abc": {"rows": [3], "next_cursor": None}}

    def handler(req):
        return httpx.Response(200, json=pages[req.url.params.get("cursor")])

    out, _ = collect(cfg(records_path="rows", pagination={"type": "cursor"}), handler)
    assert out == [1, 2, 3]


def test_link_header_pagination():
    def handler(req):
        if "page=2" in str(req.url):
            return httpx.Response(200, json=[{"n": 3}])
        return httpx.Response(
            200, json=[{"n": 1}, {"n": 2}], headers={"Link": '<https://api.test/items?page=2>; rel="next"'}
        )

    out, _ = collect(cfg(pagination={"type": "link_header"}), handler)
    assert [r["n"] for r in out] == [1, 2, 3]


def test_429_honours_retry_after_then_succeeds():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json=[{"ok": 1}])

    out, sleeps = collect(cfg(), handler)
    assert out == [{"ok": 1}] and 7.0 in sleeps


def test_5xx_retries_with_exponential_backoff():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, json=[])

    _, sleeps = collect(cfg(), handler)
    assert sleeps == [0.5, 1.0]


def test_gives_up_after_max_retries_with_retryable_error():
    with pytest.raises(ApiFetchError) as e:
        collect(cfg(), lambda req: httpx.Response(500))
    assert e.value.retryable and "4 attempts" in str(e.value)


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_permanent(status):
    with pytest.raises(ApiFetchError) as e:
        collect(cfg(), lambda req: httpx.Response(status))
    assert not e.value.retryable


def test_network_errors_are_retried():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] < 2:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json=[1])

    out, _ = collect(cfg(), handler)
    assert out == [1]


def test_client_side_throttle_spaces_requests():
    t = {"now": 0.0}
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        t["now"] += s

    def handler(req):
        return httpx.Response(200, json=[{}] * 2 if req.url.params["page"] != "3" else [])

    c = cfg(rate_limit={"requests_per_second": 2}, pagination={"type": "page", "page_size": 2})
    list(iter_api_records(c, client=client_for(handler), sleep=sleep, clock=lambda: t["now"]))
    assert len(sleeps) == 2 and all(abs(s - 0.5) < 1e-9 for s in sleeps)


def test_bad_records_path_and_invalid_json_are_permanent():
    with pytest.raises(ApiFetchError, match="did not resolve to a list"):
        collect(cfg(records_path="data"), lambda r: httpx.Response(200, json={"data": {"x": 1}}))
    with pytest.raises(ApiFetchError, match="not valid JSON"):
        collect(cfg(), lambda r: httpx.Response(200, content=b"<html>"))


def test_max_pages_guard_stops_runaway_pagination():
    with pytest.raises(ApiFetchError, match="max_pages"):
        collect(
            cfg(pagination={"type": "page", "page_size": 1, "max_pages": 3}), lambda r: httpx.Response(200, json=[1])
        )


def test_env_header_resolution(monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "s3cret")
    assert resolve_headers({"Authorization": "env:MY_TOKEN", "X": "plain"}) == {"Authorization": "s3cret", "X": "plain"}
    with pytest.raises(ApiFetchError) as e:
        resolve_headers({"A": "env:DOES_NOT_EXIST"})
    assert not e.value.retryable


def test_config_validation():
    with pytest.raises(ValueError):
        ApiConfig(url="ftp://x")
