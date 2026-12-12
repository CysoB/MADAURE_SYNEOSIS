"""Writes the API's OpenAPI schema (source of the generated TypeScript client)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from synoesis.api.main import app

target = Path(sys.argv[1] if len(sys.argv) > 1 else "frontend/openapi.json")
target.write_text(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"OpenAPI schema written to {target}")
