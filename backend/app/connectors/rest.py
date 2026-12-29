"""Generic REST connector: auth headers, four pagination styles, rate limiting, retries."""

import os
import re
import time
from collections.abc import Callable, Iterator
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, model_validator

from app.pipeline.mapping import get_path


class ApiFetchError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class Pagination(BaseModel):
    type: Literal["none", "page", "offset", "cursor", "link_header"] = "none"
    page_size: int = Field(default=100, ge=1, le=10000)
    size_param: str = "per_page"  # page / link_header / cursor: page-size parameter
    page_param: str = "page"  # type=page
    start_page: int = 1
    offset_param: str = "offset"  # type=offset
    limit_param: str = "limit"
    cursor_param: str = "cursor"  # type=cursor
    next_cursor_path: str = "next_cursor"  # dot path into the JSON response
    max_pages: int = Field(default=10000, ge=1)


class RateLimit(BaseModel):
    requests_per_second: float | None = Field(default=None, gt=0)  # client-side throttle
    max_retries: int = Field(default=5, ge=0, le=20)  # for 429 / 5xx / network errors
    backoff_base_seconds: float = Field(default=1.0, ge=0)
    backoff_max_seconds: float = Field(default=60.0, ge=0)
    respect_retry_after: bool = True


class ApiConfig(BaseModel):
    url: str
    method: Literal["GET", "POST"] = "GET"
    headers: dict[str, str] = Field(default_factory=dict)  # values may be "env:VAR_NAME"
    query_params: dict[str, str] = Field(default_factory=dict)
    body: dict[str, Any] | None = None
    records_path: str | None = None  # dot path to the list; None => response is the list
    pagination: Pagination = Field(default_factory=Pagination)
    rate_limit: RateLimit = Field(default_factory=RateLimit)
    timeout_seconds: float = Field(default=30, gt=0)

    @model_validator(mode="after")
    def _url(self) -> "ApiConfig":
        if not re.match(r"^https?://", self.url):
            raise ValueError("url must start with http:// or https://")
        return self


def resolve_headers(headers: dict[str, str]) -> dict[str, str]:
    """`env:NAME` values are read from the worker's environment so secrets stay out of the DB."""
    out = {}
    for k, v in headers.items():
        if v.startswith("env:"):
            name = v[4:]
            if name not in os.environ:
                raise ApiFetchError(f"environment variable '{name}' (for header '{k}') is not set", retryable=False)
            v = os.environ[name]
        out[k] = v
    return out


def _next_link(resp: httpx.Response) -> str | None:
    link = resp.links.get("next")
    return link["url"] if link else None


class _Throttle:
    def __init__(self, rps: float | None, clock: Callable[[], float], sleep: Callable[[float], None]):
        self.interval = 1.0 / rps if rps else 0.0
        self.clock, self.sleep = clock, sleep
        self._last: float | None = None

    def wait(self) -> None:
        if self.interval:
            if self._last is not None:
                delta = self.clock() - self._last
                if delta < self.interval:
                    self.sleep(self.interval - delta)
            self._last = self.clock()


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("Retry-After")
    if v and v.strip().isdigit():
        return float(v)
    return None


def iter_api_records(
    cfg: ApiConfig,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Any]:
    """Yield every record from every page. Raises ApiFetchError (retryable flag set)."""
    own = client is None
    client = client or httpx.Client(timeout=cfg.timeout_seconds, follow_redirects=True)
    headers = resolve_headers(cfg.headers)
    throttle = _Throttle(cfg.rate_limit.requests_per_second, clock, sleep)
    pg = cfg.pagination
    try:
        url: str | None = cfg.url
        params = dict(cfg.query_params)
        page, offset, cursor = pg.start_page, 0, None
        for _ in range(pg.max_pages):
            q = dict(params) if url == cfg.url else {}
            if pg.type == "page":
                q.update({pg.page_param: str(page), pg.size_param: str(pg.page_size)})
            elif pg.type == "offset":
                q.update({pg.offset_param: str(offset), pg.limit_param: str(pg.page_size)})
            elif pg.type == "cursor":
                q[pg.size_param] = str(pg.page_size)
                if cursor:
                    q[pg.cursor_param] = str(cursor)
            elif pg.type == "link_header" and url == cfg.url:
                q[pg.size_param] = str(pg.page_size)
            resp = _request(client, cfg, url, q, headers, throttle, sleep)
            try:
                payload = resp.json()
            except ValueError:
                raise ApiFetchError("response was not valid JSON", retryable=False) from None
            rows = get_path(payload, cfg.records_path) if cfg.records_path else payload
            if rows is None:
                rows = []
            if not isinstance(rows, list):
                raise ApiFetchError(f"records_path '{cfg.records_path}' did not resolve to a list", retryable=False)
            yield from rows

            if pg.type == "none":
                return
            if pg.type == "page":
                if len(rows) < pg.page_size:
                    return
                page += 1
            elif pg.type == "offset":
                if len(rows) < pg.page_size:
                    return
                offset += len(rows)
            elif pg.type == "cursor":
                cursor = get_path(payload, pg.next_cursor_path)
                if not cursor:
                    return
            elif pg.type == "link_header":
                url = _next_link(resp)
                if not url:
                    return
        raise ApiFetchError(f"stopped after max_pages={pg.max_pages}", retryable=False)
    finally:
        if own:
            client.close()


def _request(
    client: httpx.Client, cfg: ApiConfig, url: str | None, params: dict, headers: dict,
    throttle: _Throttle, sleep: Callable[[float], None],
) -> httpx.Response:  # fmt: skip
    rl = cfg.rate_limit
    last: str = ""
    for attempt in range(rl.max_retries + 1):
        throttle.wait()
        try:
            resp = client.request(cfg.method, url or cfg.url, params=params or None, headers=headers, json=cfg.body)
        except httpx.TransportError as e:
            last = f"network error: {e}"
        else:
            if resp.status_code < 400:
                return resp
            if resp.status_code in (429, 500, 502, 503, 504):
                last = f"HTTP {resp.status_code}"
                wait = _retry_after(resp) if rl.respect_retry_after else None
                if wait is not None:
                    sleep(min(wait, rl.backoff_max_seconds))
                    continue
            else:  # 4xx other than 429: retrying will not help
                raise ApiFetchError(
                    f"HTTP {resp.status_code} from {resp.request.url.copy_with(query=None)}", retryable=False
                )
        if attempt < rl.max_retries:
            sleep(min(rl.backoff_base_seconds * (2**attempt), rl.backoff_max_seconds))
    raise ApiFetchError(f"gave up after {rl.max_retries + 1} attempts ({last})", retryable=True)
