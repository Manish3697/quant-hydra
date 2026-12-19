"""
Quant Hydra — Phase 18 Verification Suite
==========================================
Verifies:
  1. `whale_liquidity` indicator in `INDICATOR_CATALOG` and `/api/indicators/compute`
     returns causal `liquidity_lines`, `trap_markers`, `crowd_squeeze`, and `status_label`.
  2. `whale-bank-liquidity` strategy in `get_strategy()` (while keeping `STRATEGY_NAMES`
     backward-compatible) generates valid signals/overlays and is served by `/api/signals/{symbol}`.
  3. Strict Bar Replay `end_ts` cutoff across `/api/signals/{symbol}`,
     `/api/indicators/compute`, `/api/patterns/{symbol}`, `/api/confluence/{symbol}`,
     and `/api/forecast/cone/{symbol}` — zero bars or overlays leak past `end_ts`.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from backend.indicators import INDICATOR_CATALOG, compute_single_indicator
from core.features import compute_features
from core.strategies import STRATEGY_NAMES, get_strategy


def _make_replay_df(n: int = 180, base_price: float = 2520.0, step_sec: int = 900) -> pd.DataFrame:
    t0 = 1796000000 - (n * step_sec)
    ts = np.arange(t0, t0 + n * step_sec, step_sec, dtype=np.int64)
    rng = np.random.default_rng(18)
    closes = np.full(n, base_price, dtype=float)
    for i in range(1, n):
        closes[i] = closes[i - 1] + rng.normal(0.0, 2.2)
    opens = np.roll(closes, 1)
    opens[0] = base_price
    highs = np.maximum(opens, closes) + 4.5
    lows = np.minimum(opens, closes) - 4.5
    vols = np.full(n, 1200.0, dtype=float)

    # Inject a causal sweep pattern inside prefix (bar 85) and another in future tail (bar n - 15)
    for b in (60, 72):
        highs[b] = closes[b] + 12.0
    if n > 90:
        lows[85] = closes[85] - 18.0
        closes[85] = opens[85] + 4.0
        vols[85] = 2800.0

    tail_b = n - 15
    if tail_b > 95:
        lows[tail_b] = closes[tail_b] - 24.0
        closes[tail_b] = opens[tail_b] + 6.0
        vols[tail_b] = 3600.0

    df = pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols,
        },
        index=pd.Index(ts, name="timestamp"),
    )
    df.attrs["resolution"] = "15m"
    df.attrs["symbol"] = "ETHUSD"
    return df


def test_whale_liquidity_indicator_catalog_and_compute():
    ids = [item["id"] for item in INDICATOR_CATALOG]
    assert "whale_liquidity" in ids

    df = _make_replay_df(n=180)
    payload = compute_single_indicator(df, "whale_liquidity", {})
    data = payload["data"]
    assert "liquidity_lines" in data
    assert "trap_markers" in data
    assert "status_label" in data
    assert "squeeze_guard" in data


def test_whale_bank_liquidity_strategy_causal_and_registry():
    assert "whale-bank-liquidity" not in STRATEGY_NAMES  # preserves legacy exact strategy list assertions
    strat = get_strategy("whale-bank-liquidity")
    assert strat.name == "whale-bank-liquidity"

    df = _make_replay_df(n=180)
    cutoff = 110
    df_feat_full = compute_features(df)
    df_feat_pref = compute_features(df.iloc[:cutoff])
    sigs_full = strat.generate_signals(df_feat_full)
    sigs_pref = strat.generate_signals(df_feat_pref)
    max_pref_ts = int(df.index[cutoff - 1])

    # Prefix signals must match the subset of full signals occurring up to cutoff (causal)
    full_prefix_ts = [s.timestamp for s in sigs_full if s.timestamp <= max_pref_ts]
    pref_ts = [s.timestamp for s in sigs_pref]
    assert pref_ts == full_prefix_ts

    overlays = strat.get_chart_overlays(df_feat_full)
    assert set(overlays.keys()) == {"lines", "zones", "markers"}


def test_replay_end_ts_cuts_future_across_all_endpoints(monkeypatch):
    df = _make_replay_df(n=180)
    cutoff_idx = 115
    end_ts = int(df.index[cutoff_idx])
    df_closed_full = df.iloc[:-1]

    def _fake_load_candles(sym: str, res: str = "15m", *_args, **_kwargs):
        if res != "15m":
            return pd.DataFrame()
        out = df.copy()
        out.attrs["resolution"] = res
        out.attrs["symbol"] = sym
        return out

    async def _fake_get_cached_ticker(sym: str, _df: pd.DataFrame):
        return {
            "symbol": sym,
            "mark_price": float(df_closed_full["close"].iloc[-1]),
            "funding_rate": 0.0001,
            "open_interest": 120000.0,
        }

    monkeypatch.setattr(api_main, "load_candles", _fake_load_candles)
    monkeypatch.setattr(api_main, "_get_cached_ticker", _fake_get_cached_ticker)

    client = TestClient(api_main.app)

    # 1. /api/signals with whale-bank-liquidity + end_ts
    sig_res = client.get(f"/api/signals/ETHUSD?resolution=15m&strategy=whale-bank-liquidity&end_ts={end_ts}")
    assert sig_res.status_code == 200
    sig_json = sig_res.json()
    assert "whale-bank-liquidity" in sig_json["available_strategies"]
    assert all(s["timestamp"] <= end_ts for s in sig_json["signals"])
    assert all(o["time"] <= end_ts for o in sig_json["overlays"])
    st_ov = sig_json["strategy_overlays"]
    assert all(m["time"] <= end_ts for m in st_ov["markers"])
    assert all(l["p1"]["time"] <= end_ts and l["p2"]["time"] <= end_ts for l in st_ov["lines"])
    assert all(z["t1"] <= end_ts and z["t2"] <= end_ts for z in st_ov["zones"])
    if sig_json.get("whale_psychology"):
        wp = sig_json["whale_psychology"]
        assert all(m["time"] <= end_ts for m in wp.get("trap_markers", []))
        assert all(l["t1"] <= end_ts and l["t2"] <= end_ts for l in wp.get("liquidity_lines", []))

    # 2. /api/indicators/compute with end_ts including whale_liquidity & ema_20
    ind_res = client.post(
        "/api/indicators/compute",
        json={
            "symbol": "ETHUSD",
            "resolution": "15m",
            "count": 500,
            "end_ts": end_ts,
            "indicators": [
                {"id": "ema_20", "params": {"period": 20}},
                {"id": "whale_liquidity", "params": {}},
                {"id": "lux_sessions", "params": {"show_midpoints": True}},
            ],
        },
    )
    assert ind_res.status_code == 200
    ind_json = ind_res.json()
    assert len(ind_json["timestamps"]) == cutoff_idx + 1
    assert ind_json["timestamps"][-1] == end_ts
    assert len(ind_json["indicators"]["ema_20"]["values"]) == cutoff_idx + 1
    wl = ind_json["indicators"]["whale_liquidity"]
    assert all(m["time"] <= end_ts for m in wl.get("trap_markers", []))
    assert all(l["t1"] <= end_ts and l["t2"] <= end_ts for l in wl.get("liquidity_lines", []))
    sess = ind_json["indicators"]["lux_sessions"]
    assert all(s["t_start"] <= end_ts and s["t_end"] <= end_ts for s in sess.get("sessions", []))

    # 3. /api/patterns with end_ts
    pat_res = client.get(f"/api/patterns/ETHUSD?resolution=15m&count=500&high_confluence=false&confluence_zone_only=false&min_rel_volume=0.8&end_ts={end_ts}")
    assert pat_res.status_code == 200
    pat_json = pat_res.json()
    assert all(ev["time"] <= end_ts for ev in pat_json.get("events", []))

    # 4. /api/confluence with end_ts
    conf_res = client.get(f"/api/confluence/ETHUSD?resolution=15m&strategy=whale-bank-liquidity&count=500&end_ts={end_ts}")
    assert conf_res.status_code == 200
    conf_json = conf_res.json()
    assert conf_json["timestamp"] == end_ts
    assert "bullish_prob" in conf_json and "bearish_prob" in conf_json
    if conf_json.get("whale_psychology"):
        assert all(m["time"] <= end_ts for m in conf_json["whale_psychology"].get("trap_markers", []))
    if conf_json.get("timesfm_cone"):
        assert conf_json["timesfm_cone"]["last_ts"] == end_ts

    # 5. /api/forecast/cone with end_ts
    cone_res = client.get(f"/api/forecast/cone/ETHUSD?resolution=15m&horizon=12&end_ts={end_ts}")
    assert cone_res.status_code == 200
    cone_json = cone_res.json()
    assert cone_json["last_ts"] == end_ts
    expected_close = float(df.loc[end_ts, "close"])
    assert abs(float(cone_json["last_close"]) - expected_close) < 1e-3
