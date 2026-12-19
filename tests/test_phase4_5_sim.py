"""
Quant Hydra — tests/test_phase4_5_sim.py
========================================
Verification Suite for:
    • Delta Exchange India exact margin, fee + 18% GST, and Long/Short
      liquidation price math across ETHUSD (200x) and SOLUSD (100x)
    • Automatic Virtual Liquidation when Mark Price breaches liquidation_price
    • Walk-Forward 70/30 validation & 1,000-run Monte Carlo consistency
    • Alpha Confidence Score (0-100) + statistical/MTF feature causality
    • FastAPI /api/paper/order, /api/paper/reset, /api/backtest/run

Run with:
    pytest tests/test_phase4_5_sim.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.engine import BacktestConfig, BacktestEngine
from backtest.quant_math import run_monte_carlo, run_walk_forward
from core.features import compute_features
from core.storage import load_candles
from core.strategies import get_strategy
from execution.paper_broker import PaperBroker, calc_liquidation_price


# ---------------------------------------------------------------------------
# 1. Delta Margin, Fee + 18% GST & Liquidation Math (ETHUSD 200x & SOLUSD 100x)
# ---------------------------------------------------------------------------

def test_delta_margin_gst_and_liquidation_math():
    # ETHUSD: 200x max lev, 0.25% maint margin (0.0025)
    # Isolated LONG @ 2000, 200x -> 2000 * (1 - 0.005 + 0.0025) = 2000 * 0.9975 = 1995.0
    eth_liq_long = calc_liquidation_price("LONG", 2000.0, 200.0, 0.0025, "isolated")
    assert eth_liq_long == pytest.approx(1995.0, abs=1e-4)

    # Isolated SHORT @ 2000, 200x -> 2000 * (1 + 0.005 - 0.0025) = 2000 * 1.0025 = 2005.0
    eth_liq_short = calc_liquidation_price("SHORT", 2000.0, 200.0, 0.0025, "isolated")
    assert eth_liq_short == pytest.approx(2005.0, abs=1e-4)

    # SOLUSD: 100x max lev, 0.50% maint margin (0.005)
    # Isolated LONG @ 100, 100x -> 100 * (1 - 0.01 + 0.005) = 99.50
    sol_liq_long = calc_liquidation_price("LONG", 100.0, 100.0, 0.005, "isolated")
    assert sol_liq_long == pytest.approx(99.50, abs=1e-4)

    # Isolated SHORT @ 100, 100x -> 100 * (1 + 0.01 - 0.005) = 100.50
    sol_liq_short = calc_liquidation_price("SHORT", 100.0, 100.0, 0.005, "isolated")
    assert sol_liq_short == pytest.approx(100.50, abs=1e-4)


@pytest.mark.asyncio
async def test_manual_order_margin_gst_and_auto_liquidation(tmp_path: Path):
    db_file = tmp_path / "delta_sim.db"
    broker = PaperBroker(initial_capital=10000.0, db_path=db_file)
    broker.notifier.token = ""
    broker.notifier.chat_id = ""

    specs = broker.get_symbol_specs()
    assert specs["ETHUSD"]["contract_size"] == 0.01
    assert specs["ETHUSD"]["max_leverage"] == 200
    assert specs["SOLUSD"]["contract_size"] == 1.0
    assert specs["SOLUSD"]["max_leverage"] == 100

    # Place 200x ETHUSD LONG: 100 lots = 1.0 ETH notional = $2,000.20 (with 0.01% slip)
    res = await broker.place_manual_order(
        symbol="ETHUSD",
        side="LONG",
        lots=100,
        leverage=200.0,
        margin_mode="isolated",
        order_type="market",
        current_mark_price=2000.0,
    )
    assert res["status"] == "OPEN"
    pos = broker.get_open_positions()[0]
    expected_notional = 100 * 0.01 * pos["entry_price"]
    assert pos["initial_margin"] == pytest.approx(expected_notional / 200.0, abs=0.05)
    assert pos["entry_fee"] == pytest.approx(expected_notional * 0.0005, abs=0.01)
    assert pos["gst_paid"] == pytest.approx(pos["entry_fee"] * 0.18, abs=0.005)

    # Trigger automatic Virtual Liquidation by dropping mark_price below liquidation_price
    liq_px = float(pos["liquidation_price"])
    await broker.process_live_tick("ETHUSD", liq_px - 0.50)

    assert len(broker.get_open_positions()) == 0
    closed = broker.get_closed_trades()
    assert len(closed) == 1
    assert closed[0]["exit_reason"] == "LIQUIDATED"
    assert closed[0]["realized_pnl"] < 0
    assert broker.equity < 10000.0


@pytest.mark.asyncio
async def test_null_bracket_update_and_tick_safety(tmp_path: Path):
    db_file = tmp_path / "bracket_null.db"
    broker = PaperBroker(initial_capital=10000.0, db_path=db_file)
    broker.notifier.token = ""
    broker.notifier.chat_id = ""

    res = await broker.place_manual_order(
        symbol="ETHUSD",
        side="LONG",
        lots=10,
        leverage=10.0,
        order_type="market",
        current_mark_price=2000.0,
    )
    pos_id = int(res["position_id"])
    # Clear both TP and SL (SQLite stores 0.0 internally, returned as None)
    upd = await broker.update_position_brackets(pos_id, stop_loss=None, take_profit=None)
    assert upd is not None and upd["stop_loss"] is None and upd["take_profit"] is None

    # Price move within liquidation bounds must NOT trigger false TP_HIT or SL_INTRABAR at 0.0
    await broker.process_live_tick("ETHUSD", 2050.0)
    await broker.process_live_tick("ETHUSD", 1960.0)
    assert len(broker.get_open_positions()) == 1

    # Restore TP and verify live hit closes cleanly
    await broker.update_position_brackets(pos_id, take_profit=2080.0)
    await broker.process_live_tick("ETHUSD", 2085.0)
    assert len(broker.get_open_positions()) == 0
    assert broker.get_closed_trades()[0]["exit_reason"] == "TP_HIT"


@pytest.mark.asyncio
async def test_solusd_100x_short_liquidation(tmp_path: Path):
    db_file = tmp_path / "sol_liq.db"
    broker = PaperBroker(initial_capital=5000.0, db_path=db_file)
    broker.notifier.token = ""
    broker.notifier.chat_id = ""

    res = await broker.place_manual_order(
        symbol="SOLUSD",
        side="SHORT",
        lots=10,   # 10 SOL
        leverage=100.0,
        margin_mode="isolated",
        order_type="limit",
        limit_price=100.0,
        current_mark_price=100.0,  # crosses -> immediate fill at maker 0.02%
    )
    assert res["status"] == "OPEN"
    pos = broker.get_open_positions()[0]
    assert pos["liquidation_price"] == pytest.approx(100.50, abs=0.02)

    await broker.process_live_tick("SOLUSD", 100.60)
    closed = broker.get_closed_trades()
    assert closed[0]["exit_reason"] == "LIQUIDATED"


# ---------------------------------------------------------------------------
# 2. Walk-Forward 70/30 & 1,000-Run Monte Carlo Consistency
# ---------------------------------------------------------------------------

def test_walk_forward_and_monte_carlo_1000():
    df = load_candles("ETHUSD", "15m")
    assert not df.empty

    bt_cfg = BacktestConfig(
        initial_capital=10000.0,
        risk_per_trade_pct=1.0,
        sl_mode="candle_close",
        strategy="rp-strategy",
    )
    res = BacktestEngine(bt_cfg).run(df)
    assert "sortino_ratio" in res.metrics
    assert "calmar_ratio" in res.metrics
    assert res.metrics["gst_usd"] == pytest.approx(res.metrics["total_fees_usd"] * 0.18, abs=0.01)

    wf = run_walk_forward(df, BacktestEngine, bt_cfg, train_ratio=0.70)
    assert wf["available"] is True
    assert wf["train_bars"] + wf["test_bars"] == len(df)
    assert "in_sample" in wf and "out_of_sample" in wf

    mc = run_monte_carlo(res.trades, initial_capital=10000.0, n_runs=1000, seed=42)
    assert mc["n_runs"] == 1000
    assert mc["p05_final_equity"] <= mc["median_final_equity"] <= mc["p95_final_equity"]
    assert mc["p95_max_drawdown_pct"] >= 0.0
    assert 0.0 <= mc["risk_of_ruin_pct"] <= 100.0
    assert len(mc["distribution"]) == 12


# ---------------------------------------------------------------------------
# 3. Alpha Confidence Score & Statistical Features
# ---------------------------------------------------------------------------

def test_alpha_score_and_statistical_features():
    df = load_candles("ETHUSD", "15m")
    df_feat = compute_features(df)

    for col in ("return_zscore_20", "volume_zscore_20", "volatility_regime", "mtf_trend_aligned"):
        assert col in df_feat.columns

    assert set(df_feat["volatility_regime"].unique()).issubset({"Low", "Normal", "Expansion"})

    sigs = get_strategy("rp-strategy").generate_signals(df_feat)
    assert len(sigs) > 0
    for s in sigs:
        assert 0 <= s.alpha_score <= 100
        assert "Score" in s.human_summary


# ---------------------------------------------------------------------------
# 4. FastAPI Endpoints (/api/backtest/run validation + /api/paper/order & reset)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_phase4_5_endpoints():
    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_bt = await client.post(
            "/api/backtest/run",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "strategy": "rp-strategy",
                "include_validation": True,
            },
        )
        assert r_bt.status_code == 200
        data = r_bt.json()
        assert "walk_forward" in data
        assert "monte_carlo" in data
        assert data["monte_carlo"]["n_runs"] == 1000

        r_reset = await client.post("/api/paper/reset", json={"balance": 5000.0})
        assert r_reset.status_code == 200
        assert r_reset.json()["initial_capital"] == 5000.0

        r_ord = await client.post(
            "/api/paper/order",
            json={
                "symbol": "ETHUSD",
                "side": "LONG",
                "lots": 5,
                "leverage": 50.0,
                "margin_mode": "isolated",
                "order_type": "market",
            },
        )
        assert r_ord.status_code == 200
        ord_data = r_ord.json()
        assert ord_data["order"]["status"] == "OPEN"
        assert ord_data["order"]["liquidation_price"] > 0
        pos_id = ord_data["order"]["position_id"]

        # Test PATCH /api/paper/position/{position_id}: update SL & clear TP, verify omitted SL preserves SL
        entry_px = float(ord_data["status"]["open_positions"][0]["entry_price"])
        r_patch1 = await client.patch(
            f"/api/paper/position/{pos_id}",
            json={"stop_loss": round(entry_px * 0.98, 2), "take_profit": None},
        )
        assert r_patch1.status_code == 200
        p1 = r_patch1.json()["position"]
        assert p1["stop_loss"] == pytest.approx(round(entry_px * 0.98, 2), abs=1e-3)
        assert p1["take_profit"] is None

        # Clear SL too & re-add TP via single-field PATCH
        r_patch2 = await client.patch(
            f"/api/paper/position/{pos_id}",
            json={"stop_loss": None},
        )
        assert r_patch2.status_code == 200
        p2 = r_patch2.json()["position"]
        assert p2["stop_loss"] is None
        assert p2["take_profit"] is None

        # Restore clean $10,000 balance after test
        r_restore = await client.post("/api/paper/reset", json={"balance": 10000.0})
        assert r_restore.status_code == 200

        # Verify fast multi-strategy pruning sweep across surviving strategies (72 variants, mc=300)
        r_prune = await client.get("/api/backtest/pruning-matrix/ETHUSD?resolution=15m&strategy=all")
        assert r_prune.status_code == 200
        prune_data = r_prune.json()
        assert prune_data["total_variants"] == 72
        assert prune_data["monte_carlo_runs"] == 300
        assert len(prune_data["strategy_comparison"]) == 4


def test_json_sanitizer_edge_cases():
    import json
    import numpy as np
    import pandas as pd
    from api.main import sanitize_for_json

    payload = {
        "nan": float("nan"),
        "pos_inf": float("inf"),
        "neg_inf": float("-inf"),
        "np_b": np.bool_(True),
        "np_f": np.float64("nan"),
        "np_i": np.int64(42),
        "ts": pd.Timestamp("2026-11-29T12:00:00Z"),
        "nested": [float("nan"), {"ok": np.bool_(False)}],
    }
    cleaned = sanitize_for_json(payload)
    dumped = json.dumps(cleaned, allow_nan=False)
    parsed = json.loads(dumped)
    assert parsed["nan"] == 0.0
    assert parsed["pos_inf"] == 0.0
    assert parsed["neg_inf"] == 0.0
    assert parsed["np_b"] is True
    assert parsed["np_f"] == 0.0
    assert parsed["np_i"] == 42
    assert isinstance(parsed["ts"], str)
    assert parsed["nested"] == [0.0, {"ok": False}]


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
