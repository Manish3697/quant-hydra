"""
Quant Hydra — AI Strategy Lab Async Job, Shared Feature & 15m Cache Verification
===============================================================================
Verifies:
  1. `POST /api/strategy-lab/diagnostics/start` spawns a background job immediately
     and returns `job_id`, `status="running"`, and `total_agents=11`.
  2. `GET /api/strategy-lab/diagnostics/status/{job_id}` exposes live progress
     (`completed_agents`, `total_agents`, `current_agent_name`, `percent`,
     `partial_reports`) and reaches `completed` with all 11 strategy agents
     including `qhs-strategy` and strictly NaN/Infinity-free JSON.
  3. 15-minute SQLite diagnostics cache hits cleanly (<200ms), `force_refresh=True`
     bypasses cached entries, and `invalidate_diagnostics_cache` clears entries.
  4. `_get_or_compute_shared_bundle` computes `compute_causal_whale_arrays` and
     MTF features once per `(symbol, resolution, lookback_days)` window instead of
     once per strategy agent.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from typing import Any, Dict, List

import httpx
import numpy as np
import pandas as pd
import pytest

import api.main as api_main
import backend.ai_strategy_agents as ai_agents
import core.storage as storage


def _make_ohlcv_df(base_ts: int, count: int, step: int = 900) -> pd.DataFrame:
    rows: List[Dict[str, Any]] = []
    for i in range(count):
        wave = math.sin(i / 7.0) * 32.0 + math.cos(i / 19.0) * 14.0 + i * 0.12
        o = 2400.0 + wave
        c = o + (7.5 if i % 3 != 0 else -6.25)
        h = max(o, c) + 9.0
        l = min(o, c) - 9.0
        rows.append(
            {
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "volume": 140.0 + (i % 9) * 18.0,
            }
        )
    idx = pd.Index([base_ts + i * step for i in range(count)], name="timestamp")
    return pd.DataFrame(rows, index=idx)


def _reset_caches(monkeypatch: pytest.MonkeyPatch, tmp_db: Any) -> None:
    monkeypatch.setattr(storage, "_SQLITE_DB", tmp_db)
    with ai_agents._SHARED_FEATURE_LOCK:
        ai_agents._SHARED_FEATURE_CACHE.clear()
    with api_main._get_diag_lock():
        api_main._diagnostics_jobs.clear()


def test_shared_feature_bundle_computed_once_and_15m_sqlite_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    tmp_db = tmp_path / "ai_lab_cache.db"
    _reset_caches(monkeypatch, tmp_db)

    step = 900
    base_ts = 1794000000 - (1794000000 % step)
    synth_df = _make_ohlcv_df(base_ts, 320, step=step)

    monkeypatch.setattr(ai_agents, "load_agent_ohlcv", lambda *_args, **_kwargs: synth_df.copy())

    whale_calls = 0
    orig_whale = ai_agents.compute_causal_whale_arrays

    def _counted_whale(df_in: pd.DataFrame, *args: Any, **kwargs: Any) -> Any:
        nonlocal whale_calls
        whale_calls += 1
        return orig_whale(df_in, *args, **kwargs)

    monkeypatch.setattr(ai_agents, "compute_causal_whale_arrays", _counted_whale)

    # Cold 11-agent suite run should compute shared whale arrays once (never 11 times)
    res_cold = ai_agents.run_ai_lab_suite(
        strategy_id="all",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=180,
        force_refresh=True,
        db_path=tmp_db,
    )
    assert res_cold["cached"] is False
    assert len(res_cold["reports"]) == 11
    assert any(r["strategy_id"] == "qhs-strategy" for r in res_cold["reports"])
    assert whale_calls == 1
    json.dumps(res_cold, allow_nan=False)

    # Warm cached call should finish well under 200ms and invoke 0 extra feature passes
    t0 = time.perf_counter()
    res_cached = ai_agents.run_ai_lab_suite(
        strategy_id="all",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=180,
        force_refresh=False,
        db_path=tmp_db,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res_cached["cached"] is True
    assert len(res_cached["reports"]) == 11
    assert elapsed_ms < 200.0
    assert whale_calls == 1

    # force_refresh=True bypasses SQLite cache
    res_forced = ai_agents.run_ai_lab_suite(
        strategy_id="all",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=180,
        force_refresh=True,
        db_path=tmp_db,
    )
    assert res_forced["cached"] is False
    assert len(res_forced["reports"]) == 11

    # Cache invalidation works cleanly
    ai_agents.invalidate_diagnostics_cache("ETHUSD", db_path=tmp_db)
    assert ai_agents.get_cached_diagnostics("ETHUSD", "15m", 180, "all", db_path=tmp_db) is None


def test_strategy_lab_async_start_status_and_aliases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    tmp_db = tmp_path / "ai_lab_jobs.db"
    _reset_caches(monkeypatch, tmp_db)

    step = 900
    base_ts = 1794000000 - (1794000000 % step)
    synth_df = _make_ohlcv_df(base_ts, 320, step=step)

    monkeypatch.setattr(ai_agents, "load_agent_ohlcv", lambda *_args, **_kwargs: synth_df.copy())
    monkeypatch.setattr(api_main, "load_candles", lambda *_args, **_kwargs: synth_df.copy())

    async def _noop_sync(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(api_main, "sync_latest_candles", _noop_sync)

    async def _run_async() -> None:
        transport = httpx.ASGITransport(app=api_main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            t_start = time.perf_counter()
            start_res = await client.post(
                "/api/strategy-lab/diagnostics/start",
                json={
                    "strategy_id": "all",
                    "symbol": "ETHUSD",
                    "resolution": "15m",
                    "lookback_days": 180,
                    "force_refresh": True,
                },
            )
            start_ms = (time.perf_counter() - t_start) * 1000.0
            assert start_res.status_code == 200
            start_json = start_res.json()
            assert start_json["status"] == "running"
            assert start_json["total_agents"] == 11
            assert isinstance(start_json["job_id"], str) and len(start_json["job_id"]) >= 8
            # Returns asynchronously without blocking for the diagnostics run
            assert start_ms < 500.0

            job_id = start_json["job_id"]
            final_status: Dict[str, Any] = {}
            deadline = time.perf_counter() + 45.0
            while time.perf_counter() < deadline:
                poll_res = await client.get(f"/api/strategy-lab/diagnostics/status/{job_id}")
                assert poll_res.status_code == 200
                poll_json = poll_res.json()
                json.dumps(poll_json, allow_nan=False)
                assert 0.0 <= float(poll_json["percent"]) <= 100.0
                if poll_json["status"] == "completed":
                    final_status = poll_json
                    break
                assert poll_json["status"] == "running"
                await asyncio.sleep(0.08)

            assert final_status.get("status") == "completed"
            assert final_status["completed_agents"] == 11
            assert final_status["total_agents"] == 11
            assert final_status["percent"] == 100.0
            assert final_status["result"] is not None
            reports = final_status["result"]["reports"]
            assert len(reports) == 11
            assert {r["strategy_id"] for r in reports} >= {"qhs-strategy", "rp-strategy"}

            # Alias /api/ai-lab/diagnostics/start should hit the fresh 15m cache immediately
            alias_res = await client.post(
                "/api/ai-lab/diagnostics/start",
                json={
                    "strategy_id": "all",
                    "symbol": "ETHUSD",
                    "resolution": "15m",
                    "lookback_days": 180,
                    "force_refresh": False,
                },
            )
            assert alias_res.status_code == 200
            alias_job = alias_res.json()["job_id"]

            cached_status: Dict[str, Any] = {}
            deadline2 = time.perf_counter() + 10.0
            while time.perf_counter() < deadline2:
                st = (await client.get(f"/api/ai-lab/diagnostics/status/{alias_job}")).json()
                if st["status"] == "completed":
                    cached_status = st
                    break
                await asyncio.sleep(0.05)

            assert cached_status.get("status") == "completed"
            assert cached_status.get("cached") is True
            assert len(cached_status["result"]["reports"]) == 11

            # Non-existent job returns HTTP 404 JSON detail
            missing_res = await client.get("/api/strategy-lab/diagnostics/status/nonexistent_job_id")
            assert missing_res.status_code == 404

    asyncio.run(_run_async())
