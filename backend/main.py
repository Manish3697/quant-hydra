"""
Quant Hydra — backend/main.py
===============================
Backend directory ASGI entrypoint (`uvicorn main:app` from `backend/`).
Normalizes project root onto `sys.path` and CWD before re-exporting FastAPI `app`
from `api.main`, ensuring identical behavior whether launched from project root
(`uvicorn api.main:app`) or `backend/` (`uvicorn main:app`).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))
if Path.cwd() != _PROJECT_ROOT:
    os.chdir(_PROJECT_ROOT)

from api.main import app  # noqa: E402,F401

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="127.0.0.1",
        port=8000,
        reload=False,
        log_level="info",
        access_log=False,
    )
