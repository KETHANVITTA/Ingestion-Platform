"""Tiny HTTP health endpoint for processes that are not web servers (worker, scheduler)."""

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer

from sqlalchemy import text

from app.config import get_settings
from app.db import get_engine


def check_dependencies() -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        out["postgres"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["postgres"] = f"error: {e.__class__.__name__}"
    try:
        import redis

        redis.Redis.from_url(get_settings().redis_url, socket_timeout=2).ping()
        out["redis"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["redis"] = f"error: {e.__class__.__name__}"
    return out


def start_health_server(service: str, extra: Callable[[], dict] | None = None, port: int | None = None) -> HTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            deps = check_dependencies() if self.path.startswith("/health/ready") else {}
            ok = all(v == "ok" for v in deps.values())
            body = {"status": "ok" if ok else "degraded", "service": service, **deps, **(extra() if extra else {})}
            payload = json.dumps(body).encode()
            self.send_response(200 if ok else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args) -> None:  # silence default access log
            pass

    server = HTTPServer(("0.0.0.0", port or get_settings().health_port), Handler)  # noqa: S104
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
