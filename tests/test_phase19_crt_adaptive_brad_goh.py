"""
Quant Hydra — Phase 19 Verification Suite
==========================================
Verifies:
  1. `backend/adaptive_brain.py`:
       - ATR-elastic `0.25*ATR(14)` dynamic volatility proximity scaling
       - 5-pillar concept alignment score (`25 + 25 + 20 + 20 + 10 = 100%`) with `>= 72%` gate
  2. `backend/strategies/crt_strategy.py` (`crt-strategy`):
       - Casual HTF CRT High/Low range marking, wick sweep + reclaim close inside range
       - Aggressive & Conservative retest entry modes, SL beyond sweep wick, CRT overlays
       - Zero lookahead (`prefix` signals == `full` signals up to cutoff)
       - Backward-compatible `STRATEGY_NAMES` preservation
  3. Upgraded `core/strategies/brad_goh_structure.py`:
       - 6 toggleable suite modules (`crt`, `market_structure`, `market_shift_scalper`,
         `liquidity_targeting`, `dlc_mechanical`, `order_blocks_pd`)
       - External (1H) vs Internal (15m) structure, Protected H/L tags, Sequential Liquidity Cascade
  4. FastAPI wiring (`/api/signals`, `/api/confluence`, `/api/workspace/state`):
       - `crt-strategy`, `brad_goh_modules` query filtering, `adaptive_concept` telemetry
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from backend.adaptive_brain import (
    atr_elastic_proximity,
    compute_dynamic_atr_tolerance,
    evaluate_adaptive_concept_snapshot,
    score_5pillar_concept_alignment,
)
from backend.strategies.crt_strategy import CRTStrategy
from core.features import compute_features
from core.strategies import STRATEGY_NAMES, get_strategy
from core.strategies.brad_goh_structure import (
    BRAD_GOH_MODULE_KEYS,
    BradGohStructureStrategy,
    normalize_brad_goh_modules,
)


def _make_crt_synthetic_df(n: int = 240, step_sec: int = 900) -> pd.DataFrame:
    """Build deterministic 15m data spanning multiple 1H CRT buckets with explicit sweeps & reclaims."""
    # Align start to exact 1H boundary (1795996800 % 3600 == 0)
    t0 = 1795996800 - (n * step_sec)
    t0 -= t0 % 3600
    ts = np.arange(t0, t0 + n * step_sec, step_sec, dtype=np.int64)
    rng = np.random.default_rng(19)

    opens = np.zeros(n, dtype=float)
    highs = np.zeros(n, dtype=float)
    lows = np.zeros(n, dtype=float)
    closes = np.zeros(n, dtype=float)
    vols = np.full(n, 1400.0, dtype=float)

    px = 2600.0
    for i in range(n):
        drift = 0.65 if i < 120 else (-0.45 if i < 168 else 0.75)
        move = drift + float(rng.normal(0.0, 2.0))
        o = px
        c = o + move
        h = max(o, c) + abs(float(rng.normal(2.5, 0.8)))
        l = min(o, c) - abs(float(rng.normal(2.5, 0.8)))
        opens[i], highs[i], lows[i], closes[i] = o, h, l, c
        px = c

    # Construct an explicit clean 1H CRT bucket (bars 128..131, indices % 4 == 0..3) and bullish sweep+reclaim at bar 133
    b_start = 128
    b_end = b_start + 3
    crt_lo = float(np.min(lows[b_start : b_end + 1]))
    crt_hi = crt_lo + 28.0
    highs[b_start + 1] = crt_hi
    for j in range(b_start, b_end + 1):
        lows[j] = max(lows[j], crt_lo)
        highs[j] = min(highs[j], crt_hi)
        opens[j] = min(max(opens[j], crt_lo + 4.0), crt_hi - 4.0)
        closes[j] = min(max(closes[j], crt_lo + 5.0), crt_hi - 5.0)
    lows[b_start] = crt_lo
    highs[b_end] = crt_hi

    # Sweep below crt_lo & reclaim close strictly back inside [crt_lo, crt_hi] with displacement + FVG follow-through
    sw_i = b_end + 2  # bar 133 (first/second bar of next 1H bucket)
    opens[sw_i] = crt_lo + 3.5
    lows[sw_i] = crt_lo - 9.0
    closes[sw_i] = crt_lo + 8.5
    highs[sw_i] = crt_lo + 10.5
    vols[sw_i] = 3200.0

    # Displacement / retest bar for conservative mode
    ret_i = sw_i + 1
    opens[ret_i] = crt_lo + 8.5
    lows[ret_i] = crt_lo + 3.0
    closes[ret_i] = crt_lo + 16.0
    highs[ret_i] = crt_lo + 17.0
    vols[ret_i] = 2800.0

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(ts, name="timestamp"),
    )
    df.attrs["resolution"] = "15m"
    df.attrs["symbol"] = "ETHUSD"
    return df


def test_adaptive_brain_elastic_atr_and_5pillar_scoring():
    tol_low_vol = compute_dynamic_atr_tolerance(close=2500.0, atr=5.0, base_atr_mult=0.25)
    tol_high_vol = compute_dynamic_atr_tolerance(close=2500.0, atr=35.0, base_atr_mult=0.25)
    assert tol_low_vol > 0.0
    assert tol_high_vol > tol_low_vol

    inside = atr_elastic_proximity(2505.0, 2500.0, 2510.0, atr=20.0, elastic_atr_mult=0.25)
    assert inside["inside"] is True
    assert inside["near_or_inside"] is True
    assert inside["score"] == 1.0

    # Misses boundary slightly, within 0.25*ATR tolerance
    near = atr_elastic_proximity(2496.5, 2500.0, 2510.0, atr=20.0, elastic_atr_mult=0.25)
    assert near["inside"] is False
    assert near["near_or_inside"] is True
    assert 0.55 <= near["score"] < 1.0

    far = atr_elastic_proximity(2420.0, 2500.0, 2510.0, atr=20.0, elastic_atr_mult=0.25)
    assert far["near_or_inside"] is False
    assert far["score"] < 0.55

    strong = score_5pillar_concept_alignment(
        side="LONG",
        close=2496.5,
        atr=20.0,
        h1_bias="BULLISH",
        h4_bias="BULLISH",
        daily_bias="BULLISH",
        m15_bias="BULLISH",
        equilibrium=2520.0,
        poi_low=2500.0,
        poi_high=2510.0,
        has_sweep=True,
        has_market_shift=True,
        has_displacement=True,
        has_fvg=True,
        vol_ratio=1.55,
        adx_14=26.0,
        threshold_pct=72.0,
    )
    assert strong["passes"] is True
    assert strong["concept_score_pct"] >= 72.0
    assert abs(sum(strong["pillars"].values()) - strong["concept_score_pct"]) <= 0.6

    weak = score_5pillar_concept_alignment(
        side="LONG",
        close=2620.0,
        atr=20.0,
        h1_bias="BEARISH",
        h4_bias="BEARISH",
        daily_bias="BEARISH",
        m15_bias="BEARISH",
        equilibrium=2520.0,
        poi_low=2450.0,
        poi_high=2460.0,
        has_sweep=False,
        has_market_shift=False,
        has_displacement=False,
        has_fvg=False,
        vol_ratio=0.6,
        adx_14=12.0,
        threshold_pct=72.0,
    )
    assert weak["passes"] is False
    assert weak["concept_score_pct"] < 40.0

    df = _make_crt_synthetic_df(160)
    df_feat = compute_features(df)
    snap = evaluate_adaptive_concept_snapshot(df_feat, equilibrium=float(df_feat["close"].median()))
    assert snap["available"] is True
    assert 0.0 <= snap["best_score_pct"] <= 100.0
    assert snap["dominant_side"] in ("LONG", "SHORT", "NEUTRAL")


def test_crt_strategy_registry_causal_signals_and_overlays():
    # Backward compatibility: exact STRATEGY_NAMES preserved for phase4/phase9 tests
    assert STRATEGY_NAMES == [
        "rp-strategy",
        "brad-goh-market-structure",
        "session-orb",
        "retracement_finder",
    ]
    strat_agg = get_strategy("crt-strategy", entry_mode="aggressive")
    strat_cons = get_strategy("crt", entry_mode="conservative")
    assert isinstance(strat_agg, CRTStrategy)
    assert strat_agg.name == "crt-strategy"
    assert strat_cons.name == "crt-strategy"

    df = _make_crt_synthetic_df(200)
    df_feat = compute_features(df)
    sigs_full = strat_agg.generate_signals(df_feat)
    sigs_cons = strat_cons.generate_signals(df_feat)
    overlays = strat_agg.get_chart_overlays(df_feat)
    assert set(overlays.keys()) == {"lines", "zones", "markers"}
    assert len(overlays["lines"]) > 0
    assert len(overlays["zones"]) > 0
    assert len(sigs_full) >= 1, "CRTStrategy aggressive should emit at least 1 signal on synthetic sweep+reclaim"
    assert isinstance(sigs_cons, list)

    for sig in sigs_full:
        assert np.isfinite(sig.entry_price)
        assert np.isfinite(sig.stop_loss)
        assert np.isfinite(sig.take_profit)
        if sig.side == "LONG":
            assert sig.stop_loss < sig.entry_price < sig.take_profit
        else:
            assert sig.take_profit < sig.entry_price < sig.stop_loss

    # Causal prefix equivalence (zero lookahead)
    cutoff = 150
    max_ts = int(df.index[cutoff - 1])
    df_pref = compute_features(df.iloc[:cutoff])
    sigs_pref = strat_agg.generate_signals(df_pref)
    assert [s.timestamp for s in sigs_pref] == [s.timestamp for s in sigs_full if s.timestamp <= max_ts]


def test_brad_goh_suite_modules_and_toggling():
    assert set(BRAD_GOH_MODULE_KEYS) == {
        "crt",
        "market_structure",
        "market_shift_scalper",
        "liquidity_targeting",
        "dlc_mechanical",
        "order_blocks_pd",
    }
    all_off = normalize_brad_goh_modules("none")
    assert all(v is False for v in all_off.values())

    df = _make_crt_synthetic_df(200)
    df_feat = compute_features(df)

    bg_off = BradGohStructureStrategy(modules=all_off)
    assert bg_off.generate_signals(df_feat) == []
    ov_off = bg_off.get_chart_overlays(df_feat)
    assert ov_off == {"lines": [], "zones": [], "markers": []}

    bg_full = BradGohStructureStrategy(modules={k: True for k in BRAD_GOH_MODULE_KEYS})
    ov_full = bg_full.get_chart_overlays(df_feat)
    line_ids_full = {l.get("id") for l in ov_full["lines"]}
    assert "bg_pd_equilibrium" in line_ids_full

    bg_no_ob = BradGohStructureStrategy(modules={**{k: True for k in BRAD_GOH_MODULE_KEYS}, "order_blocks_pd": False})
    ov_no_ob = bg_no_ob.get_chart_overlays(df_feat)
    line_ids_no_ob = {l.get("id") for l in ov_no_ob["lines"]}
    assert "bg_pd_equilibrium" not in line_ids_no_ob

    # Causal check across full Brad Goh suite
    cutoff = 150
    max_ts = int(df.index[cutoff - 1])
    sigs_full = bg_full.generate_signals(df_feat)
    sigs_pref = bg_full.generate_signals(compute_features(df.iloc[:cutoff]))
    assert [s.timestamp for s in sigs_pref] == [s.timestamp for s in sigs_full if s.timestamp <= max_ts]


def test_api_crt_brad_goh_modules_and_adaptive_confluence(monkeypatch):
    df = _make_crt_synthetic_df(200)
    df_closed = df.iloc[:-1]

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
            "mark_price": float(df_closed["close"].iloc[-1]),
            "funding_rate": 0.0001,
            "open_interest": 100000.0,
        }

    monkeypatch.setattr(api_main, "load_candles", _fake_load_candles)
    monkeypatch.setattr(api_main, "_get_cached_ticker", _fake_get_cached_ticker)
    api_main._signal_cache.clear()
    api_main._confluence_cache.clear()

    client = TestClient(api_main.app)

    # 1. /api/signals with crt-strategy
    res_crt = client.get("/api/signals/ETHUSD?resolution=15m&strategy=crt-strategy&brad_goh_modules=crt,market_structure")
    assert res_crt.status_code == 200
    j_crt = res_crt.json()
    assert "crt-strategy" in j_crt["available_strategies"]
    assert j_crt["adaptive_concept"]["available"] is True
    assert j_crt["brad_goh_modules"]["crt"] is True
    assert j_crt["brad_goh_modules"]["dlc_mechanical"] is False

    # 2. /api/signals with brad_goh_modules=none
    res_none = client.get("/api/signals/ETHUSD?resolution=15m&strategy=none&brad_goh_modules=none")
    assert res_none.status_code == 200
    j_none = res_none.json()
    assert j_none["signals"] == []
    assert j_none["strategy_overlays"] == {"lines": [], "zones": [], "markers": []}
    assert all(v is False for v in j_none["brad_goh_modules"].values())

    # 3. /api/confluence preserves 14 votes + attaches adaptive_concept
    res_conf = client.get("/api/confluence/ETHUSD?resolution=15m&strategy=crt-strategy&count=200")
    assert res_conf.status_code == 200
    j_conf = res_conf.json()
    assert len(j_conf["votes"]) == 14
    assert j_conf["adaptive_concept"]["available"] is True
    assert 0.0 <= j_conf["adaptive_concept"]["best_score_pct"] <= 100.0

    # 4. /api/workspace/state persists bradGohSuite & crt-strategy cleanly
    ws_payload = {
        "workspace_id": "test_phase19",
        "updated_at": 1796001234567,
        "state": {
            "version": 3,
            "symbol": "ETHUSD",
            "resolution": "15m",
            "selectedStrategy": "crt-strategy",
            "activeStrategy": "crt-strategy",
            "bradGohSuite": {
                "crt": True,
                "market_structure": False,
                "market_shift_scalper": True,
                "liquidity_targeting": True,
                "dlc_mechanical": False,
                "order_blocks_pd": True,
            },
        },
    }
    put_res = client.put("/api/workspace/state", json=ws_payload)
    assert put_res.status_code == 200
    get_res = client.get("/api/workspace/state?workspace_id=test_phase19")
    assert get_res.status_code == 200
    get_json = get_res.json()
    assert get_json["found"] is True
    assert get_json["state"]["selectedStrategy"] == "crt-strategy"
    assert get_json["state"]["bradGohSuite"]["market_structure"] is False
    assert get_json["state"]["bradGohSuite"]["crt"] is True
