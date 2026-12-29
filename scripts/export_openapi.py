#!/usr/bin/env python3
"""Write docs/openapi.json from the FastAPI app (no running services needed).
CI fails if the committed file is stale:  python scripts/export_openapi.py && git diff --exit-code docs/openapi.json"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("CANONICAL_SCHEMA_PATH", str(ROOT / "backend" / "canonical_schema.json"))

from app.api.main import app  # noqa: E402

out = ROOT / "docs" / "openapi.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n")
print(f"wrote {out.relative_to(ROOT)} ({len(app.openapi()['paths'])} paths)")
