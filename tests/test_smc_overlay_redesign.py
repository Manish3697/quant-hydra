"""
Quant Hydra — SMC Clutter-Free Overlay Redesign Backend Metadata Tests
======================================================================
Verifies enriched level/marker metadata emitted for borderless micro-tags,
horizontal rays, swept pruning, and hover tooltips without breaking legacy keys.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from backend.strategies.crt_strategy import CRTStrategy
from backend.whale_psychology import analyze_whale_psychology
from core.data_collector import (
    WebSocketCollector,
    clamp_clock_offset_ms,
    floor_bucket_sec,
    get_current_active_bucket_sec,
)
from core.features import compute_features
from core.strategies.brad_goh_structure import BradGohStructureStrategy


def _make_sample_df(n: int = 160, step: int = 900) -> pd.DataFrame:
    ts0 = 1796200000
    times = [ts0 + i * step for i in range(n)]
    rng = np.random.default_rng(42)
    closes = 2000.0 + np.cumsum(rng.normal(0.0, 4.0, size=n))
    opens = np.roll(closes, 1)
    opens[0] = closes[0]
    highs = np.maximum(opens, closes) + np.abs(rng.normal(2.5, 1.0, size=n))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(2.5, 1.0, size=n))
    vols = np.full(n, 1000.0)

    # Inject clean Equal Highs at bars 40 & 50, then sweep at bar 58
    highs[40] = 2040.0
    highs[50] = 2040.4
    highs[58] = 2044.0
    closes[58] = 2036.0
    vols[58] = 2600.0

    # Inject clean Equal Lows at bars 80 & 90 (remain active/unswept unless broken)
    lows[80] = 1950.0
    lows[90] = 1950.3
    closes[80:115] = np.maximum(closes[80:115], 1955.0)
    opens[80:115] = np.maximum(opens[80:115], 1954.0)
    lows[91:] = np.maximum(lows[91:], 1953.0)

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(times, name="timestamp"),
    )
    df.attrs["symbol"] = "ETHUSD"
    return df


def test_whale_psychology_emits_ray_anchor_and_detail_metadata():
    df = _make_sample_df()
    wp = analyze_whale_psychology(df, symbol="ETHUSD")

    for ln in wp.get("liquidity_lines", []):
        assert "t1" in ln and "t2" in ln and "swept" in ln and "detail" in ln and "pivot2_time" in ln
        assert isinstance(ln["t1"], int) and isinstance(ln["t2"], int) and isinstance(ln["pivot2_time"], int)
        assert isinstance(ln["detail"], str) and len(ln["detail"]) > 0

    for il in wp.get("inducement_levels", []):
        assert "t1" in il and "t2" in il and "swept" in il and "detail" in il
        assert isinstance(il["t1"], int) and il["t1"] > 0
        assert il["side"] in ("BULLISH", "BEARISH")

    for tm in wp.get("trap_markers", []):
        if tm.get("kind") in ("INDUCEMENT_TRAP", "FAKEOUT_SWEEP"):
            assert "detail" in tm and len(str(tm["detail"])) > 0


def test_brad_goh_and_crt_overlays_include_price_and_detail_for_hover():
    df = _make_sample_df(n=220)
    df_feat = compute_features(df)
    df_feat.attrs["symbol"] = "ETHUSD"
    strat = BradGohStructureStrategy(
        modules={
            "market_structure": True,
            "liquidity_targeting": True,
            "market_shift_scalper": True,
            "order_blocks_pd": True,
            "crt": True,
            "dlc_mechanical": True,
        }
    )
    ov = strat.get_chart_overlays(df_feat)
    for m in ov.get("markers", []):
        assert "detail" in m and isinstance(m["detail"], str)
        if m.get("text") in ("Protected High", "Protected Low"):
            assert "price" in m and m["price"] is not None
            assert "confirm_time" in m and isinstance(m["confirm_time"], int)

    crt = CRTStrategy().get_chart_overlays(df_feat)
    for m in crt.get("markers", []):
        assert "detail" in m and "price" in m


async def test_ws_collector_all_trades_aggregates_forming_candle():
    trades_seen = []

    async def _on_trade(sym, payload):
        trades_seen.append((sym, payload))

    col = WebSocketCollector(symbols=["ETHUSD"], resolutions=["15m"], on_trade=_on_trade)
    subs = col._build_subscriptions()
    names = {ch["name"] for ch in subs}
    assert "all_trades" in names
    assert "v2/ticker" in names
    assert "candlestick_15m" in names

    now_sec = int(time.time())
    bucket_ts = (now_sec // 900) * 900
    col._latest_candles[("ETHUSD", "15m")] = {
        "time": bucket_ts,
        "open": 2000.0,
        "high": 2002.0,
        "low": 1998.0,
        "close": 2001.0,
        "volume": 10.0,
    }
    raw_trade = json.dumps({
        "type": "all_trades",
        "symbol": "ETHUSD",
        "price": 2008.5,
        "size": 2.5,
        "buyer_role": "taker",
        "timestamp": int(now_sec * 1_000_000),
    })
    await col._handle_message(raw_trade)

    assert len(trades_seen) == 1
    assert trades_seen[0][1]["price"] == 2008.5
    c_live = col.get_latest_candle("ETHUSD", "15m")
    assert c_live is not None
    assert c_live["close"] == 2008.5
    assert c_live["high"] == 2008.5
    assert c_live["volume"] == 12.5


def test_ws_live_stream_emits_zero_delay_tick_fields(monkeypatch):
    class _DummyCollector:
        is_connected = True

        async def ensure_subscription(self, *_args, **_kwargs):
            return None

    async def _fake_ensure():
        return _DummyCollector()

    async def _fake_cached_ticker(_sym, _df):
        return {"symbol": "ETHUSD", "mark_price": 1990.0, "close": 1990.0, "exchange_ts_ms": int(time.time() * 1000)}

    monkeypatch.setattr(api_main, "_ensure_ws_collector", _fake_ensure)
    monkeypatch.setattr(api_main, "_get_cached_ticker", _fake_cached_ticker)
    monkeypatch.setattr(api_main, "_schedule_background_refresh", lambda *a, **k: None)

    client = TestClient(api_main.app)
    with client.websocket_connect("/ws/live/ETHUSD/15m") as ws:
        frame = ws.receive_json()
        assert frame["type"] == "tick"
        assert "tick_price" in frame and "exchange_ts_ms" in frame and "server_ts_ms" in frame
        assert frame["symbol"] == "ETHUSD" and frame["resolution"] == "15m"
        assert frame["candle"] is not None


async def test_ws_collector_drops_out_of_order_candle_and_opens_new_bucket_only_on_trade():
    col = WebSocketCollector(symbols=["ETHUSD"], resolutions=["15m"])
    current_bucket = (int(time.time()) // 900) * 900
    base_bucket = current_bucket - 900
    col._latest_candles[("ETHUSD", "15m")] = {
        "time": base_bucket,
        "open": 2000.0,
        "high": 2002.0,
        "low": 1998.0,
        "close": 2001.0,
        "volume": 10.0,
    }

    # Out-of-order older candlestick_15m packet (microseconds) must be ignored
    older_candle = json.dumps({
        "type": "candlestick_15m",
        "symbol": "ETHUSD",
        "candle_start_time": (base_bucket - 900) * 1_000_000,
        "open": 1900.0,
        "high": 1910.0,
        "low": 1890.0,
        "close": 1905.0,
        "volume": 99.0,
    })
    await col._handle_message(older_candle)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == base_bucket and cur["close"] == 2001.0

    # Stale out-of-order trade in previous bucket must be ignored
    stale_trade = json.dumps({
        "type": "all_trades",
        "symbol": "ETHUSD",
        "price": 1950.0,
        "size": 5.0,
        "timestamp": (base_bucket - 60) * 1_000_000,
    })
    await col._handle_message(stale_trade)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == base_bucket and cur["close"] == 2001.0

    # Zero-volume price move without trade_id in current bucket must NOT fabricate a flat candle
    next_bucket = current_bucket
    idle_trade = json.dumps({
        "type": "all_trades",
        "symbol": "ETHUSD",
        "price": 2003.0,
        "size": 0.0,
        "timestamp": (next_bucket + 1) * 1_000_000,
    })
    await col._handle_message(idle_trade)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == base_bucket

    # Real executed trade with volume in active bucket opens the new candle cleanly
    real_trade = json.dumps({
        "type": "all_trades",
        "symbol": "ETHUSD",
        "price": 2004.0,
        "size": 1.5,
        "trade_id": "t_real_1",
        "timestamp": (next_bucket + 2) * 1_000_000,
    })
    await col._handle_message(real_trade)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == next_bucket and cur["open"] == 2004.0 and cur["volume"] == 1.5

    # Future bucket (next_bucket + 900, e.g. 19:00 during 18:46) MUST be strictly rejected
    future_bucket = next_bucket + 900
    future_candle = json.dumps({
        "type": "candlestick_15m",
        "symbol": "ETHUSD",
        "candle_start_time": future_bucket * 1_000_000,
        "open": 2010.0,
        "high": 2012.0,
        "low": 2009.0,
        "close": 2011.0,
        "volume": 25.0,
        "timestamp": (future_bucket + 5) * 1_000_000,
    })
    await col._handle_message(future_candle)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == next_bucket and abs(col._clock_offset_ms) <= 5000


def test_ws_live_stream_does_not_create_phantom_flat_candle_on_idle_heartbeat(monkeypatch):
    class _DummyCollector:
        is_connected = True

        async def ensure_subscription(self, *_args, **_kwargs):
            return None

    async def _fake_ensure():
        return _DummyCollector()

    prior_bucket = ((int(time.time()) // 900) - 1) * 900
    next_bucket_ms = (prior_bucket + 900 + 25) * 1000
    seed_df = pd.DataFrame(
        [{"open": 1990.0, "high": 1998.0, "low": 1985.0, "close": 1995.0, "volume": 123.4}],
        index=pd.Index([prior_bucket], name="time"),
    )

    async def _fake_cached_ticker(_sym, _df):
        return {
            "symbol": "ETHUSD",
            "mark_price": 1995.0,
            "close": 1995.0,
            "exchange_ts_ms": next_bucket_ms,
        }

    monkeypatch.setattr(api_main, "_ensure_ws_collector", _fake_ensure)
    monkeypatch.setattr(api_main, "_get_cached_ticker", _fake_cached_ticker)
    monkeypatch.setattr(api_main, "load_candles", lambda *_a, **_k: seed_df)
    monkeypatch.setattr(api_main, "_schedule_background_refresh", lambda *a, **k: None)
    monkeypatch.setitem(api_main._state["latest_candles"], ("ETHUSD", "15m"), None)
    monkeypatch.setitem(api_main._state["latest_tickers"], "ETHUSD", None)

    client = TestClient(api_main.app)
    with client.websocket_connect("/ws/live/ETHUSD/15m") as ws:
        frame = ws.receive_json()
        assert frame["type"] == "tick"
        assert frame["event_type"] == "heartbeat"
        assert frame["candle"] is not None
        assert frame["candle"]["time"] == prior_bucket
        assert frame["candle"]["volume"] == 123.4


def test_system_shutdown_dry_run_endpoint():
    client = TestClient(api_main.app)
    res = client.post("/api/system/shutdown?dry_run=true")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "shutting_down"
    assert body["dry_run"] is True
    assert isinstance(body["backend_pid"], int) and body["backend_pid"] > 0
    assert isinstance(body["frontend_pids"], list)


def test_floor_only_bucketing_and_clock_offset_clamp():
    base = 1796907600  # exact 900s boundary (18:45:00 IST)
    assert floor_bucket_sec(base + 899, 900) == base  # never round/ceil to next boundary
    assert floor_bucket_sec((base + 899) * 1000, 900) == base
    assert floor_bucket_sec((base + 899) * 1_000_000, 900) == base
    assert clamp_clock_offset_ms(950_000) == 5000
    assert clamp_clock_offset_ms(-950_000) == -5000


async def test_ws_collector_rejects_future_bucket_and_supports_trade_id_rollover():
    col = WebSocketCollector(symbols=["ETHUSD"], resolutions=["15m"])
    active_bucket = get_current_active_bucket_sec(900)
    prev_bucket = active_bucket - 900
    col._latest_candles[("ETHUSD", "15m")] = {
        "time": prev_bucket,
        "open": 1990.0,
        "high": 1995.0,
        "low": 1988.0,
        "close": 1992.0,
        "volume": 50.0,
    }

    # Corrupted future trade (+15m ahead) cannot advance clock offset beyond ±5000ms or open a future bar
    future_trade = json.dumps({
        "type": "all_trades",
        "symbol": "ETHUSD",
        "price": 2100.0,
        "size": 10.0,
        "trade_id": "future_999",
        "timestamp": (active_bucket + 915) * 1_000_000,
    })
    await col._handle_message(future_trade)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == prev_bucket
    assert abs(col._clock_offset_ms) <= 5000

    # New trade_id in active bucket transitions cleanly once synced clock >= active_bucket
    executed_trade = json.dumps({
        "type": "all_trades",
        "symbol": "ETHUSD",
        "price": 1996.5,
        "size": 0.0,
        "trade_id": "exec_101",
        "timestamp": (active_bucket + 1) * 1_000_000,
    })
    await col._handle_message(executed_trade)
    cur = col.get_latest_candle("ETHUSD", "15m")
    assert cur is not None and cur["time"] == active_bucket and cur["close"] == 1996.5


def test_api_candles_market_and_ws_reject_future_candles(monkeypatch):
    class _DummyCollector:
        is_connected = True

        async def ensure_subscription(self, *_args, **_kwargs):
            return None

    async def _fake_ensure():
        return _DummyCollector()

    active_bucket = (int(time.time()) // 900) * 900
    closed_bucket = active_bucket - 900
    future_bucket = active_bucket + 900

    mixed_df = pd.DataFrame(
        [
            {"open": 1980.0, "high": 1990.0, "low": 1975.0, "close": 1988.0, "volume": 100.0},
            {"open": 1988.0, "high": 1994.0, "low": 1986.0, "close": 1991.0, "volume": 42.0},
            {"open": 1991.0, "high": 1991.0, "low": 1991.0, "close": 1991.0, "volume": 0.0},
        ],
        index=pd.Index([closed_bucket, active_bucket, future_bucket], name="timestamp"),
    )

    monkeypatch.setattr(api_main, "_ensure_ws_collector", _fake_ensure)
    monkeypatch.setattr(api_main, "load_candles", lambda *_a, **_k: mixed_df)
    monkeypatch.setattr(api_main, "_schedule_background_refresh", lambda *a, **k: None)
    monkeypatch.setitem(api_main._state["latest_candles"], ("ETHUSD", "15m"), {
        "time": future_bucket,
        "open": 1999.0,
        "high": 1999.0,
        "low": 1999.0,
        "close": 1999.0,
        "volume": 5.0,
        "exchange_ts_ms": (future_bucket + 20) * 1000,
    })

    client = TestClient(api_main.app)
    c_res = client.get("/api/candles/ETHUSD?resolution=15m&sync=false")
    assert c_res.status_code == 200
    c_times = [c["time"] for c in c_res.json()["candles"]]
    assert c_times == [closed_bucket, active_bucket]

    m_res = client.get("/api/market/ETHUSD?resolution=15m&sync=false")
    assert m_res.status_code == 200
    m_times = [c["time"] for c in m_res.json()["candles"]]
    assert m_times == [closed_bucket, active_bucket]

    with client.websocket_connect("/ws/live/ETHUSD/15m") as ws:
        frame = ws.receive_json()
        assert frame["candle"] is not None
        assert frame["candle"]["time"] == active_bucket
        assert abs(int(frame.get("clock_offset_ms") or 0)) <= 5000



