"""
Quant Hydra — Research Lab, Paper-Trade Observer & Strategy Radar Tests
=========================================================================
Verifies:
  1. SQLite persistence (`indicator_paper_trades`, `indicator_rankings`, `strategy_paper_trades`)
  2. All 7 confirmed non-repainting indicator detectors & historical parameter calibration
  3. Real-time tick SL/TP settlement & 24-bar timeout lifecycle
  4. Unified 12-strategy aggregator & live strategy ranking list (including QHS Strategy, preserving Phase 9 pruning)
  5. 3-mode Win-Rate-Weighted Confluence Radar (`indicators`, `strategies`, `combined`)
  6. FastAPI endpoints (`/api/research-lab/overview|indicators|strategies|trades/{symbol}`)
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from backend.research_lab import (
    INDICATOR_EXPERIMENT_CATALOG,
    UNIFIED_STRATEGY_CATALOG,
    compute_combined_confluence_radar,
    evaluate_indicator_experiments,
    evaluate_strategy_aggregator,
    get_live_indicator_paper_trades,
    get_live_strategy_paper_trades,
    process_live_tick_for_experiments,
)
from backend.research_lab.indicator_experiments import _open_paper_trade_sync, evaluate_open_trades_on_bars
from core.storage import _ensure_quant_tables_sync


def _make_trend_ohlcv(n: int = 240, step: int = 900, base: float = 2000.0) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    start_ts = 1_765_000_000
    ts = np.arange(start_ts, start_ts + n * step, step, dtype=np.int64)
    wave = np.sin(np.linspace(0, 6.0 * np.pi, n)) * 28.0 + np.linspace(0.0, 55.0, n)
    noise = np.cumsum(rng.normal(0.0, 2.2, size=n))
    closes = base + wave + noise
    opens = np.concatenate(([closes[0] - 1.5], closes[:-1]))
    spreads = np.abs(rng.normal(4.5, 1.8, size=n)) + 1.0
    highs = np.maximum(opens, closes) + spreads * 0.65
    lows = np.minimum(opens, closes) - spreads * 0.65
    vols = rng.uniform(800.0, 3200.0, size=n)
    df = pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": vols,
            "datetime": pd.to_datetime(ts, unit="s", utc=True),
        },
        index=pd.Index(ts, name="time"),
    )
    return df


def test_research_lab_tables_and_indicator_calibration(tmp_path: Path):
    db_file = tmp_path / "rl_test.db"
    _ensure_quant_tables_sync(db_file)
    with sqlite3.connect(db_file) as conn:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert {"indicator_paper_trades", "indicator_rankings", "strategy_paper_trades"} <= tables

    df = _make_trend_ohlcv(220)
    res = evaluate_indicator_experiments(
        df,
        symbol="ETHUSD",
        resolution="15m",
        db_path=db_file,
        record_live_trades=True,
    )
    rankings = res["rankings"]
    assert len(rankings) == len(INDICATOR_EXPERIMENT_CATALOG) == 7
    expected_ids = {item["id"] for item in INDICATOR_EXPERIMENT_CATALOG}
    assert {r["indicator_id"] for r in rankings} == expected_ids
    assert [r["rank"] for r in rankings] == list(range(1, 8))
    for r in rankings:
        assert r["active_signal"] in ("LONG", "SHORT", "WAIT")
        assert r["trust_badge"] in ("High Trust", "Testing", "Low Trust")
        assert -100 <= r["conviction"] <= 100
        assert np.isfinite(r["historical_win_rate"])
        assert np.isfinite(r["historical_profit_factor"])

    # LuxAlgo calibration picks a valid method & params
    lux_row = next(r for r in rankings if r["indicator_id"] == "lux_trendlines")
    assert lux_row["best_params"]["calc_method"] in ("ATR", "Stdev", "Linreg")


def test_paper_trade_tick_tp_sl_and_24bar_timeout(tmp_path: Path):
    db_file = tmp_path / "observer.db"
    _ensure_quant_tables_sync(db_file)
    base_ts = 1_765_000_000

    # Open 1 LONG indicator trade (TP at 2040, SL at 1970) and 1 SHORT strategy trade (SL at 2030, TP at 1960)
    _open_paper_trade_sync(
        db_file,
        "indicator_paper_trades",
        symbol="ETHUSD",
        resolution="15m",
        entity_id="supertrend",
        entity_name="SuperTrend",
        side="LONG",
        entry_price=2000.0,
        stop_loss=1970.0,
        take_profit=2040.0,
        atr_at_entry=20.0,
        entry_ts=base_ts,
    )
    _open_paper_trade_sync(
        db_file,
        "strategy_paper_trades",
        symbol="ETHUSD",
        resolution="15m",
        entity_id="rp_strategy",
        entity_name="RP Strategy",
        side="SHORT",
        entry_price=2000.0,
        stop_loss=2030.0,
        take_profit=1960.0,
        atr_at_entry=20.0,
        entry_ts=base_ts,
    )

    closed = process_live_tick_for_experiments("ETHUSD", tick_price=2042.0, tick_ts=base_ts + 60, db_path=db_file)
    assert closed == 2

    ind_trades = get_live_indicator_paper_trades("ETHUSD", "15m", db_path=db_file)
    strat_trades = get_live_strategy_paper_trades("ETHUSD", "15m", db_path=db_file)
    assert ind_trades[0]["status"] == "CLOSED" and ind_trades[0]["outcome"] == "WIN" and ind_trades[0]["exit_reason"] == "TP_HIT"
    assert strat_trades[0]["status"] == "CLOSED" and strat_trades[0]["outcome"] == "LOSS" and strat_trades[0]["exit_reason"] == "SL_HIT"

    # Verify 24-bar timeout settlement cleanly resolves non-hitting trades
    _open_paper_trade_sync(
        db_file,
        "indicator_paper_trades",
        symbol="BTCUSD",
        resolution="15m",
        entity_id="ema_cross",
        entity_name="EMA 9/21 Trend Crossover",
        side="LONG",
        entry_price=50000.0,
        stop_loss=49000.0,
        take_profit=52000.0,
        atr_at_entry=500.0,
        entry_ts=base_ts,
    )
    ts_bars = np.arange(base_ts, base_ts + 26 * 900, 900, dtype=np.int64)
    flat_df = pd.DataFrame({
        "timestamp": ts_bars,
        "open": np.full(26, 50100.0),
        "high": np.full(26, 50250.0),
        "low": np.full(26, 49950.0),
        "close": np.full(26, 50200.0),
        "volume": np.full(26, 100.0),
    })
    evaluate_open_trades_on_bars(db_file, "indicator_paper_trades", "BTCUSD", "15m", flat_df)
    btc_trades = get_live_indicator_paper_trades("BTCUSD", "15m", db_path=db_file)
    assert btc_trades[0]["status"] == "CLOSED"
    assert btc_trades[0]["exit_reason"] == "TIMEOUT_24B"
    assert btc_trades[0]["bars_held"] == 24
    assert btc_trades[0]["outcome"] == "WIN"


def test_unified_strategy_aggregator_and_3mode_radar(tmp_path: Path):
    db_file = tmp_path / "strat_agg.db"
    df = _make_trend_ohlcv(220)
    ind_res = evaluate_indicator_experiments(df, symbol="ETHUSD", resolution="15m", db_path=db_file)
    strat_res = evaluate_strategy_aggregator(df, symbol="ETHUSD", resolution="15m", db_path=db_file)

    rankings = strat_res["rankings"]
    assert len(rankings) == len(UNIFIED_STRATEGY_CATALOG) == 12
    assert {r["strategy_id"] for r in rankings} == {s["id"] for s in UNIFIED_STRATEGY_CATALOG}
    assert "qhs_strategy" in {r["strategy_id"] for r in rankings}
    assert [r["rank"] for r in rankings] == list(range(1, 13))
    for r in rankings:
        assert r["active_signal"] in ("LONG", "SHORT", "NO SETUP")
        assert -100 <= r["conviction"] <= 100

    radar = compute_combined_confluence_radar(indicator_payload=ind_res, strategy_payload=strat_res)
    modes = radar["modes"]
    assert set(modes.keys()) == {"indicators", "strategies", "combined"}
    for mode_key, m in modes.items():
        assert 0.0 <= m["confluence_score_pct"] <= 100.0
        assert m["net_bias"] in ("STRONG LONG", "LONG", "NEUTRAL", "SHORT", "STRONG SHORT")
        assert isinstance(m["agreeing"], list) and isinstance(m["conflicting"], list)
    assert len(modes["indicators"]["spokes"]) == 7
    assert len(modes["strategies"]["spokes"]) == 12
    assert len(modes["combined"]["spokes"]) == 19


def test_research_lab_fastapi_endpoints(monkeypatch):
    sample_df = _make_trend_ohlcv(200)
    monkeypatch.setattr(api_main, "load_candles", lambda *_a, **_k: sample_df)
    client = TestClient(api_main.app)

    r_over = client.get("/api/research-lab/overview/ETHUSD?resolution=15m&count=200")
    assert r_over.status_code == 200
    over = r_over.json()
    assert len(over["indicators"]["rankings"]) == 7
    assert len(over["strategies"]["rankings"]) == 12
    assert set(over["radar"]["modes"].keys()) == {"indicators", "strategies", "combined"}
    # Strictly NaN/Inf-free JSON
    txt = json.dumps(over, allow_nan=False)
    assert "NaN" not in txt and "Infinity" not in txt

    r_ind = client.get("/api/research-lab/indicators/ETHUSD?resolution=15m&count=200")
    assert r_ind.status_code == 200 and len(r_ind.json()["rankings"]) == 7

    r_str = client.get("/api/research-lab/strategies/ETHUSD?resolution=15m&count=200")
    assert r_str.status_code == 200 and len(r_str.json()["rankings"]) == 12

    r_tr = client.get("/api/research-lab/trades/ETHUSD?resolution=15m&kind=all&limit=20")
    assert r_tr.status_code == 200
    assert "indicator_trades" in r_tr.json() and "strategy_trades" in r_tr.json()
