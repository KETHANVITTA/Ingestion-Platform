"""Mock partner API used to demo the REST connector.

* auth:        header `X-API-Key` (env MOCK_API_KEY, default "demo-key")  -> 401 otherwise
* rate limit:  more than MOCK_RATE_LIMIT requests in one second          -> 429 + Retry-After: 1
* flakiness:   the first request for page 2 fails once with 503 (set MOCK_FLAKY_ONCE=0 to disable)
* pagination:  GET /v1/products?page=1&per_page=25         -> {"data": [...], "meta": {...}}
               GET /v1/products/cursor?limit=25&cursor=... -> {"items": [...], "next_cursor": "..."}
"""

import json
import os
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

PRODUCTS = json.loads((Path(__file__).parent / "products.json").read_text())
API_KEY = os.environ.get("MOCK_API_KEY", "demo-key")
RATE_LIMIT = int(os.environ.get("MOCK_RATE_LIMIT", "5"))
FLAKY_ONCE = os.environ.get("MOCK_FLAKY_ONCE", "1") == "1"

app = FastAPI(title="Mock partner API")
_lock = threading.Lock()
_recent: deque[float] = deque()
_flaked = False


def guard(x_api_key: str | None = Header(default=None)):
    if x_api_key != API_KEY:
        raise HTTPException(401, "invalid or missing API key")
    now = time.monotonic()
    with _lock:
        while _recent and now - _recent[0] > 1.0:
            _recent.popleft()
        if len(_recent) >= RATE_LIMIT:
            raise HTTPException(429, "rate limit exceeded", headers={"Retry-After": "1"})
        _recent.append(now)


@app.get("/health")
def health():
    return {"status": "ok", "service": "mock-api", "products": len(PRODUCTS)}


@app.get("/v1/products", dependencies=[Depends(guard)])
def products(page: int = Query(1, ge=1), per_page: int = Query(25, ge=1, le=100)):
    global _flaked
    if FLAKY_ONCE and page == 2 and not _flaked:
        _flaked = True
        return JSONResponse({"error": "temporary upstream failure"}, status_code=503)
    start = (page - 1) * per_page
    total = len(PRODUCTS)
    return {
        "data": PRODUCTS[start : start + per_page],
        "meta": {"page": page, "per_page": per_page, "total": total, "total_pages": -(-total // per_page)},
    }


@app.get("/v1/products/cursor", dependencies=[Depends(guard)])
def products_cursor(limit: int = Query(25, ge=1, le=100), cursor: str | None = None):
    start = int(cursor) if cursor and cursor.isdigit() else 0
    end = start + limit
    return {"items": PRODUCTS[start:end], "next_cursor": str(end) if end < len(PRODUCTS) else None}
