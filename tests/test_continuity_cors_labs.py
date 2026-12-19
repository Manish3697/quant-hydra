"""
Quant Hydra — Continuity, CORS, Strategy Normalization & Labs Verification Suite
================================================================================
Verifies:
  1. `ensure_candle_continuity`, `detect_candle_gap_ranges`, `recover_candle_gaps`,
     and `/api/candles/{symbol}` gap detection + targeted recovery + 0-trade
     synthetic continuity bars with zero skipped timestamps and <150ms offline cache-first.
  2. Strategy key normalization (`QHS Strategy`, `QHS Strategy (TL + FVG + Liquidity)`,
     `RP & ORB Sweep (15m + 1H Close)`, `RP & ORB Sweep`, `All Strategy Agents`),
     `qhs-strategy` in AI Lab (`list_ai_agents`, single-agent & All Strategy Agents),
     and `NaN`/`Infinity`/`-Infinity` float sanitization on 0-trade runs.
  3. `CORSMiddleware` headers for `http://127.0.0.1:3000` and `http://localhost:3000`,
     and global exception handler returning valid JSON `{"detail": ...}` with CORS headers.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock

import httpx
import numpy as np
import pandas as pd
import pytest

import api.main as api_main
from backend.ai_strategy_agents import list_ai_agents, run_ai_lab_suite
from backtest.engine import BacktestConfig, BacktestEngine, BacktestResult
from backtest.quant_math import sanitize_for_json
from core import data_collector
from core.strategies import normalize_strategy_id


def _make_ohlcv_df(base_ts: int, count: int, step: int = 900, flat: bool = False) -> pd.DataFrame:
    rows: List[Dict[str, Any]] = []
    for i in range(count):
        if flat:
            px = 2500.0
            rows.append({
                "open": px,
                "high": px,
                "low": px,
                "close": px,
                "volume": 0.0,
            })
        else:
            wave = math.sin(i / 6.0) * 25.0 + i * 0.25
            o = 2500.0 + wave
            c = o + (6.0 if i % 2 == 0 else -4.5)
            h = max(o, c) + 8.0
            l = min(o, c) - 8.0
            rows.append({
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "volume": 120.0 + (i % 7) * 15.0,
            })
    idx = pd.Index([base_ts + i * step for i in range(count)], name="timestamp")
    return pd.DataFrame(rows, index=idx)


def test_ensure_candle_continuity_and_gap_detection():
    step = 900
    base_ts = 1796000000 - (1796000000 % step)
    active_bucket = base_ts + 8 * step

    # Bars at 0, 1, 4, 5, 8 -> missing closed bars [2, 3] and [6, 7]
    raw_candles = [
        {"time": base_ts + 0 * step, "open": 100.0, "high": 105.0, "low": 99.0, "close": 104.0, "volume": 10.0},
        {"time": base_ts + 1 * step, "open": 104.0, "high": 108.0, "low": 103.0, "close": 107.5, "volume": 12.0},
        {"time": base_ts + 4 * step, "open": 107.5, "high": 112.0, "low": 106.0, "close": 110.0, "volume": 18.0},
        {"time": base_ts + 5 * step, "open": 110.0, "high": 114.0, "low": 109.0, "close": 111.25, "volume": 9.0},
        {"time": active_bucket, "open": 111.25, "high": 113.0, "low": 110.5, "close": 112.0, "volume": 4.0},
    ]

    gaps = data_collector.detect_candle_gap_ranges(
        raw_candles,
        resolution="15m",
        current_active_bucket_sec=active_bucket,
    )
    assert gaps == [
        (base_ts + 2 * step, base_ts + 3 * step),
        (base_ts + 6 * step, base_ts + 7 * step),
    ]

    repaired = data_collector.ensure_candle_continuity(
        raw_candles,
        resolution="15m",
        current_active_bucket_sec=active_bucket,
    )
    times = [int(c["time"]) for c in repaired]
    assert times == [base_ts + i * step for i in range(9)]
    for i in range(1, len(times)):
        assert times[i] - times[i - 1] == step

    by_ts = {int(c["time"]): c for c in repaired}
    for m in (2, 3):
        bar = by_ts[base_ts + m * step]
        assert bar["volume"] == 0.0
        assert bar["open"] == bar["high"] == bar["low"] == bar["close"] == 107.5
        assert bar.get("synthetic") is True
    for m in (6, 7):
        bar = by_ts[base_ts + m * step]
        assert bar["volume"] == 0.0
        assert bar["open"] == bar["high"] == bar["low"] == bar["close"] == 111.25
        assert bar.get("synthetic") is True


def test_ensure_candle_continuity_never_fabricates_future_active_bars():
    step = 900
    base_ts = 1796000000 - (1796000000 % step)
    active_bucket = base_ts + 2 * step

    raw_candles = [
        {"time": base_ts + 0 * step, "open": 200.0, "high": 202.0, "low": 199.0, "close": 201.0, "volume": 5.0},
        {"time": base_ts + 5 * step, "open": 205.0, "high": 206.0, "low": 204.0, "close": 205.5, "volume": 5.0},
    ]
    repaired = data_collector.ensure_candle_continuity(
        raw_candles,
        resolution="15m",
        current_active_bucket_sec=active_bucket,
    )
    times = [int(c["time"]) for c in repaired]
    # Only missing closed bar (base_ts + 1 * step) should be synthesized; bars >= active_bucket are not synthesized
    assert times == [base_ts + 0 * step, base_ts + 1 * step, base_ts + 5 * step]


@pytest.mark.asyncio
async def test_api_candles_gap_recovery_and_offline_cache_first_continuity(monkeypatch, tmp_path: Path):
    step = 900
    now_s = int(time.time())
    active_bucket = now_s - (now_s % step)
    base_ts = active_bucket - 12 * step

    # Local Parquet misses bars 3, 4, 5, 6
    missing_indices = {3, 4, 5, 6}
    seed_rows = [
        {
            "open": 2600.0 + i,
            "high": 2605.0 + i,
            "low": 2595.0 + i,
            "close": 2602.0 + i,
            "volume": 50.0,
        }
        for i in range(12)
        if i not in missing_indices
    ]
    seed_idx = pd.Index([base_ts + i * step for i in range(12) if i not in missing_indices], name="timestamp")
    store_df = pd.DataFrame(seed_rows, index=seed_idx)

    def _fake_load(sym: str, res: str = "15m", *_args, **_kwargs):
        return store_df.copy()

    def _fake_save(candles_list, sym: str, res: str = "15m"):
        nonlocal store_df
        df_new = pd.DataFrame(candles_list).set_index("time")
        df_new.index = pd.Index(df_new.index.to_numpy(dtype="int64"), name="timestamp")
        combined = pd.concat([store_df, df_new])
        combined = combined[~combined.index.duplicated(keep="last")].sort_index()
        store_df = combined
        return tmp_path / f"{sym}_{res}.parquet"

    # Targeted recovery recovers bars 3 and 4; 5 and 6 remain absent (0-trade period)
    async def _fake_fetch_candles(sym: str, res: str, start_ts: int, end_ts: int, client=None):
        return [
            {
                "time": base_ts + i * step,
                "open": 2600.0 + i,
                "high": 2606.0 + i,
                "low": 2594.0 + i,
                "close": 2603.0 + i,
                "volume": 77.0,
            }
            for i in (3, 4)
            if start_ts <= base_ts + i * step <= end_ts
        ]

    async def _noop_gap_sync(sym: str, res: str = "15m", start_ts=None, end_ts=None):
        return store_df.copy()

    monkeypatch.setattr(api_main, "load_candles", _fake_load)
    monkeypatch.setattr(api_main, "sync_candles_gap_range", _noop_gap_sync)
    monkeypatch.setattr(data_collector, "load_candles", _fake_load)
    monkeypatch.setattr(data_collector, "save_candles", _fake_save)
    monkeypatch.setattr(data_collector, "fetch_candles", _fake_fetch_candles)

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # 1) Synchronous targeted recovery + synthetic continuity fill
        r_backfill = await client.get(
            f"/api/candles/ETHUSD?resolution=15m&from={base_ts}&to={base_ts + 11 * step}&backfill=true"
        )
        assert r_backfill.status_code == 200
        candles_bf = r_backfill.json()["candles"]
        times_bf = [int(c["time"]) for c in candles_bf]
        assert times_bf == [base_ts + i * step for i in range(12)]
        by_ts = {int(c["time"]): c for c in candles_bf}
        # Bars 3, 4 recovered from Delta fetch
        assert by_ts[base_ts + 3 * step]["volume"] == 77.0
        assert by_ts[base_ts + 4 * step]["volume"] == 77.0
        # Bars 5, 6 synthesized with volume=0, o=h=l=c=bar[4].close
        for m in (5, 6):
            sb = by_ts[base_ts + m * step]
            assert sb["volume"] == 0.0
            assert sb["open"] == sb["high"] == sb["low"] == sb["close"] == 2607.0

        # 2) Offline cache-first with slow/failing REST must stay <150ms & continuous
        api_main._sync_cooldowns.clear()
        api_main._sync_inflight.clear()

        async def _slow_offline(*_args, **_kwargs):
            await asyncio.sleep(1.5)
            raise httpx.ConnectError("Offline")

        recover_mock = AsyncMock(side_effect=_slow_offline)
        monkeypatch.setattr(api_main, "sync_latest_candles", AsyncMock(side_effect=_slow_offline))
        monkeypatch.setattr(api_main, "recover_candle_gaps", recover_mock)

        t0 = time.perf_counter()
        r_cached = await client.get("/api/candles/ETHUSD?resolution=15m&limit=12&sync=true")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        await asyncio.sleep(0.05)

        assert r_cached.status_code == 200
        assert elapsed_ms < 150.0, f"Cache-first /api/candles took {elapsed_ms:.1f}ms"
        assert recover_mock.call_count == 1
        cached_times = [int(c["time"]) for c in r_cached.json()["candles"]]
        assert cached_times == [base_ts + i * step for i in range(12)]

    for task in list(api_main._bg_tasks):
        if not task.done():
            task.cancel()
    if api_main._bg_tasks:
        await asyncio.gather(*list(api_main._bg_tasks), return_exceptions=True)


def test_strategy_key_normalization_and_nan_inf_sanitization():
    assert normalize_strategy_id("QHS Strategy") == "qhs-strategy"
    assert normalize_strategy_id("QHS Strategy (TL + FVG + Liquidity)") == "qhs-strategy"
    assert normalize_strategy_id("QHS Strategy (LuxAlgo TL + Liq + FVG)") == "qhs-strategy"
    assert normalize_strategy_id("RP & ORB Sweep (15m + 1H Close)") == "rp-strategy"
    assert normalize_strategy_id("RP & ORB Sweep") == "rp-strategy"
    assert normalize_strategy_id("All Strategy Agents") == "all"

    # Zero-trade flat dataset backtest for both QHS & RP must produce valid JSON (no NaN/Inf)
    step = 900
    base_ts = 1795000000 - (1795000000 % step)
    df_flat = _make_ohlcv_df(base_ts, 220, step=step, flat=True)
    for raw_label, expected_id in (
        ("QHS Strategy (TL + FVG + Liquidity)", "qhs-strategy"),
        ("RP & ORB Sweep (15m + 1H Close)", "rp-strategy"),
    ):
        cfg = BacktestConfig(strategy=raw_label, symbol="ETHUSD")
        assert cfg.strategy == expected_id
        res = BacktestEngine(cfg).run(df_flat, resolution="15m")
        payload = res.to_dict()
        assert payload["metrics"]["total_trades"] == 0
        # Strict JSON serialization check (raises ValueError on NaN/Infinity/-Infinity)
        serialized = json.dumps(payload, allow_nan=False)
        assert "NaN" not in serialized and "Infinity" not in serialized

    # Explicit NaN / Infinity / -Infinity sanitization check
    dirty = BacktestResult(
        config={"strategy": "qhs-strategy"},
        metrics={
            "sharpe_ratio": float("nan"),
            "profit_factor": float("inf"),
            "sortino_ratio": float("-inf"),
            "np_nan": np.float64(np.nan),
        },
        session_breakdown={},
        regime_breakdown={},
        equity_curve=[{"time": base_ts, "equity": float("inf")}],
        trades=[],
    ).to_dict()
    assert dirty["metrics"]["sharpe_ratio"] == 0.0
    assert dirty["metrics"]["profit_factor"] == 0.0
    assert dirty["metrics"]["sortino_ratio"] == 0.0
    assert dirty["metrics"]["np_nan"] == 0.0
    assert dirty["equity_curve"][0]["equity"] == 0.0
    json.dumps(dirty, allow_nan=False)

    sanitized = sanitize_for_json({
        "a": float("nan"),
        "b": float("inf"),
        "c": float("-inf"),
        "d": np.array([1.0, np.nan, np.inf, -np.inf]),
    })
    assert sanitized == {"a": 0.0, "b": 0.0, "c": 0.0, "d": [1.0, 0.0, 0.0, 0.0]}


def test_ai_lab_qhs_and_all_strategy_agents(monkeypatch):
    import backend.ai_strategy_agents as ai_agents

    agents = list_ai_agents("ETHUSD")
    agent_ids = [a["strategy_id"] for a in agents]
    assert "qhs-strategy" in agent_ids
    assert "rp-strategy" in agent_ids
    assert len(agent_ids) == 11

    step = 900
    base_ts = 1794000000 - (1794000000 % step)
    synth_df = _make_ohlcv_df(base_ts, 260, step=step, flat=False)
    monkeypatch.setattr(ai_agents, "load_agent_ohlcv", lambda *_args, **_kwargs: synth_df.copy())

    # Single-agent with UI label
    single = run_ai_lab_suite(
        strategy_id="QHS Strategy (TL + FVG + Liquidity)",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=30,
    )
    assert len(single["reports"]) == 1
    assert single["reports"][0]["strategy_id"] == "qhs-strategy"
    json.dumps(single, allow_nan=False)

    # All Strategy Agents with UI label
    all_res = run_ai_lab_suite(
        strategy_id="All Strategy Agents",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=30,
    )
    report_ids = {r["strategy_id"] for r in all_res["reports"]}
    assert len(all_res["reports"]) == 11
    assert "qhs-strategy" in report_ids
    assert "rp-strategy" in report_ids
    json.dumps(all_res, allow_nan=False)


@pytest.mark.asyncio
async def test_cors_headers_and_global_json_exception_handler(monkeypatch):
    origins = ["http://127.0.0.1:3000", "http://localhost:3000"]

    transport = httpx.ASGITransport(app=api_main.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        for origin in origins:
            # Preflight OPTIONS
            opt_res = await client.options(
                "/api/backtest/run",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type",
                },
            )
            assert opt_res.status_code in (200, 204)
            assert opt_res.headers.get("access-control-allow-origin") == origin

            # Normal GET /api/health
            get_res = await client.get("/api/health", headers={"Origin": origin})
            assert get_res.status_code == 200
            assert get_res.headers.get("access-control-allow-origin") == origin
            assert get_res.headers.get("access-control-allow-credentials") == "true"

        # Uncaught exception triggers global_exception_handler with JSON {"detail": ...} + CORS headers
        async def _boom(*_args, **_kwargs):
            raise RuntimeError("Simulated unhandled test failure")

        monkeypatch.setattr(api_main, "_sync_and_load_closed_candles", _boom)
        for origin in origins:
            err_res = await client.post(
                "/api/backtest/run",
                json={"symbol": "ETHUSD", "resolution": "15m", "strategy": "QHS Strategy"},
                headers={"Origin": origin},
            )
            assert err_res.status_code == 500
            assert err_res.headers.get("access-control-allow-origin") == origin
            assert err_res.headers.get("access-control-allow-credentials") == "true"
            body = err_res.json()
            assert isinstance(body, dict) and "detail" in body
            assert "Simulated unhandled test failure" in body["detail"]


@pytest.mark.asyncio
async def test_api_backtest_and_ai_lab_endpoints_normalized_and_finite(monkeypatch):
    import backend.ai_strategy_agents as ai_agents

    step = 900
    now_s = int(time.time())
    active_bucket = now_s - (now_s % step)
    base_ts = active_bucket - 260 * step
    synth_df = _make_ohlcv_df(base_ts, 260, step=step, flat=False)

    async def _fake_sync_closed(_sym: str, _res: str = "15m"):
        return synth_df.copy()

    monkeypatch.setattr(api_main, "_sync_and_load_closed_candles", _fake_sync_closed)
    monkeypatch.setattr(ai_agents, "load_agent_ohlcv", lambda *_args, **_kwargs: synth_df.copy())

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        for raw_strat, expected_strat in (
            ("QHS Strategy (TL + FVG + Liquidity)", "qhs-strategy"),
            ("RP & ORB Sweep (15m + 1H Close)", "rp-strategy"),
        ):
            bt_res = await client.post(
                "/api/backtest/run",
                json={
                    "symbol": "ETHUSD",
                    "resolution": "15m",
                    "strategy": raw_strat,
                    "include_validation": False,
                },
            )
            assert bt_res.status_code == 200, bt_res.text
            bt_json = bt_res.json()
            assert bt_json["strategy"] == expected_strat
            json.dumps(bt_json, allow_nan=False)

        ai_single = await client.post(
            "/api/ai-lab/run",
            json={
                "strategy_id": "QHS Strategy (TL + FVG + Liquidity)",
                "symbol": "ETHUSD",
                "resolution": "15m",
                "lookback_days": 30,
            },
        )
        assert ai_single.status_code == 200, ai_single.text
        ai_single_json = ai_single.json()
        assert len(ai_single_json["reports"]) == 1
        assert ai_single_json["reports"][0]["strategy_id"] == "qhs-strategy"
        json.dumps(ai_single_json, allow_nan=False)

        ai_all = await client.post(
            "/api/ai-lab/run",
            json={
                "strategy_id": "All Strategy Agents",
                "symbol": "ETHUSD",
                "resolution": "15m",
                "lookback_days": 30,
            },
        )
        assert ai_all.status_code == 200, ai_all.text
        ai_all_json = ai_all.json()
        ids = {r["strategy_id"] for r in ai_all_json["reports"]}
        assert len(ai_all_json["reports"]) == 11
        assert "qhs-strategy" in ids
        assert "rp-strategy" in ids
        json.dumps(ai_all_json, allow_nan=False)
