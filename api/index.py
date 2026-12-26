"""Vercel Python serverless entrypoint for the HotelHGrand Flask API."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# On serverless platforms, avoid holding multi-connection SQLAlchemy pools across cold containers.
# Use Supabase Transaction Pooler (:6543) with NullPool unless explicitly overridden.
if os.getenv("VERCEL"):
    os.environ.setdefault("DB_POOL_USE_NULLPOOL", "true")
    os.environ.setdefault("LOG_FORMAT", "json")

from app import create_app  # noqa: E402

app = create_app()
