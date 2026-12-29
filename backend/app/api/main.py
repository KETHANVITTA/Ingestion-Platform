import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import failures, jobs, search, sources
from app.config import get_settings
from app.health_server import check_dependencies
from app.logging_config import configure_logging, get_logger
from app.search.backend import get_backend

log = get_logger("api")

DESCRIPTION = """
Ingests CSV / JSON files and REST APIs, validates and normalises records against a canonical
schema, de-duplicates them, indexes them in OpenSearch, and tracks every failure.

Typical flow: **create a source** (mapping rules + duplicate policy) -> **upload a file** or **run an
API source** -> watch the **job** -> review **rejected records** / **failures** -> **search**.
"""


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    try:
        get_backend().ensure_index()
    except Exception as e:  # noqa: BLE001 - the API must start even if search is still booting
        log.warning("search index not ready at startup", error=str(e))
    log.info("api started")
    yield


app = FastAPI(
    title="Enterprise Data Integration & Search Platform", version="1.0.0", description=DESCRIPTION, lifespan=lifespan
)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def request_logging(request: Request, call_next):
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    structlog.contextvars.bind_contextvars(request_id=rid)
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        log.error("unhandled error", path=request.url.path, exc_info=True)
        structlog.contextvars.clear_contextvars()
        return JSONResponse({"detail": "internal server error", "request_id": rid}, status_code=500)
    response.headers["x-request-id"] = rid
    if request.url.path not in ("/health", "/health/ready"):
        log.info("request", method=request.method, path=request.url.path, status=response.status_code,
                 duration_ms=round((time.perf_counter() - start) * 1000, 1))  # fmt: skip
    structlog.contextvars.clear_contextvars()
    return response


@app.get("/health", tags=["health"], summary="Liveness")
def health():
    return {"status": "ok", "service": get_settings().service_name}


@app.get("/health/ready", tags=["health"], summary="Readiness: PostgreSQL, Redis, OpenSearch")
def ready():
    deps = check_dependencies()
    try:
        deps["opensearch"] = get_backend().health()["status"]
        deps["opensearch"] = "ok" if deps["opensearch"] in ("green", "yellow") else deps["opensearch"]
    except Exception as e:  # noqa: BLE001
        deps["opensearch"] = f"error: {e.__class__.__name__}"
    ok = all(v == "ok" for v in deps.values())
    return JSONResponse({"status": "ok" if ok else "degraded", **deps}, status_code=200 if ok else 503)


for r in (sources.router, jobs.router, failures.router, search.router):
    app.include_router(r)
