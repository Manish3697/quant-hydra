"""
Quant Hydra — Cache-First Non-Blocking API & Icon Tests
=======================================================
Verifies:
  1. /api/market/ETHUSD, /api/candles/ETHUSD, /api/signals/ETHUSD serve cached
     Parquet/SQLite data immediately (<150ms even when Delta REST is offline/slow)
  2. Per-symbol 15s cooldown prevents redundant REST spam under rapid polling
  3. Brand icon assets (quant_hydra.ico multi-size, favicon.svg) exist and load
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image

import api.main as api_main


@pytest.mark.asyncio
async def test_cache_first_endpoints_non_blocking_offline(monkeypatch):
    """Even if Delta REST is offline/hanging, cached routes respond in <150ms without HTTP 500."""
    # Clear cooldowns so background refresh scheduling runs
    api_main._sync_cooldowns.clear()
    api_main._sync_inflight.clear()

    async def slow_failing_ticker(sym: str):
        await asyncio.sleep(1.5)
        raise httpx.ConnectError("Simulated offline environment")

    async def slow_failing_candles(sym: str, res: str = "15m", min_bars: int = 200):
        await asyncio.sleep(1.5)
        raise httpx.ConnectError("Simulated offline environment")

    mock_ticker = AsyncMock(side_effect=slow_failing_ticker)
    mock_candles = AsyncMock(side_effect=slow_failing_candles)
    monkeypatch.setattr(api_main, "fetch_ticker", mock_ticker)
    monkeypatch.setattr(api_main, "sync_latest_candles", mock_candles)

    # Also avoid opening an external live WebSocket to Delta during offline unit test
    class DummyCollector:
        is_connected = False

        async def ensure_subscription(self, sym: str, res: str) -> None:
            return None

    monkeypatch.setattr(api_main, "_ensure_ws_collector", AsyncMock(return_value=DummyCollector()))

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        t0 = time.perf_counter()
        r_candles = await client.get("/api/candles/ETHUSD?resolution=15m&limit=500&sync=true")
        ms_candles = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        r_market = await client.get("/api/market/ETHUSD?resolution=15m&candle_count=200&sync=true")
        ms_market = (time.perf_counter() - t1) * 1000.0

        t2 = time.perf_counter()
        r_sig = await client.get("/api/signals/ETHUSD?resolution=15m&strategy=rp-strategy&sync=true")
        ms_sig = (time.perf_counter() - t2) * 1000.0

        # Rapid repeat calls must respect 15s cooldown (no duplicate REST calls spawned)
        r_market_2 = await client.get("/api/market/ETHUSD?resolution=15m&candle_count=200&sync=true")
        await asyncio.sleep(0.05)

    assert r_candles.status_code == 200
    assert r_market.status_code == 200
    assert r_market_2.status_code == 200
    assert r_sig.status_code == 200

    assert len(r_candles.json()["candles"]) == 500
    assert len(r_market.json()["candles"]) == 200
    assert r_market.json().get("cached") is True

    # Strictly non-blocking (<150ms even with 1500ms external REST stall)
    assert ms_candles < 150.0, f"/api/candles took {ms_candles:.1f}ms"
    assert ms_market < 150.0, f"/api/market took {ms_market:.1f}ms"
    assert ms_sig < 350.0, f"/api/signals cold took {ms_sig:.1f}ms"

    # Cooldown locked external background calls to 1 trigger each inside 15s window
    assert mock_ticker.call_count == 1
    assert mock_candles.call_count == 1

    # Cancel any sleeping background mocks cleanly
    for task in list(api_main._bg_tasks):
        if not task.done():
            task.cancel()
    if api_main._bg_tasks:
        await asyncio.gather(*list(api_main._bg_tasks), return_exceptions=True)


def test_brand_icon_assets_valid():
    """Verify quant_hydra.ico contains 16..256 icon sizes and favicon.svg is present."""
    root = Path(__file__).resolve().parent.parent
    ico = root / "frontend" / "public" / "quant_hydra.ico"
    svg = root / "frontend" / "public" / "favicon.svg"

    assert ico.exists() and ico.stat().st_size > 1000
    assert svg.exists() and "<svg" in svg.read_text(encoding="utf-8")

    with Image.open(ico) as img:
        sizes = set(img.info.get("sizes") or set())
    for expected in ((16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)):
        assert expected in sizes


@pytest.mark.asyncio
async def test_health_get_head_and_backend_main_entrypoint(monkeypatch, tmp_path):
    """Verify /api/health responds immediately on GET & HEAD and backend.main resolves project root."""
    import importlib
    import os
    from core.storage import _resolve_repo_path

    # Relative data/ paths resolve strictly against project root regardless of CWD
    root = Path(__file__).resolve().parent.parent
    monkeypatch.chdir(tmp_path)
    assert _resolve_repo_path("data/quant_hydra.db") == root / "data/quant_hydra.db"

    backend_main = importlib.import_module("backend.main")
    assert backend_main.app is api_main.app
    assert Path.cwd() == root or os.path.samefile(Path.cwd(), root)

    transport = httpx.ASGITransport(app=backend_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        t0 = time.perf_counter()
        r_get = await client.get("/api/health")
        r_head = await client.head("/api/health")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert r_get.status_code == 200
    assert r_get.json()["status"] == "ok"
    assert r_head.status_code == 200
    assert elapsed_ms < 100.0, f"/api/health took {elapsed_ms:.1f}ms"
