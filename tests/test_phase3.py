"""
Quant Hydra — tests/test_phase3.py
====================================
Phase 3 Verification Test Suite:
    • Delta Exchange India ticker parsing (quotes.best_bid/ask, oi_contracts)
    • Fee deduction accuracy (0.10% round-trip taker fee)
    • Stop-loss mode contrast: candle_close vs intrabar on synthetic wick sweep
    • Equity curve accounting consistency on 30-day ETHUSD data
    • FastAPI /api/backtest/run and /api/backtest/pruning-matrix/ETHUSD endpoints

Run with:
    pytest tests/test_phase3.py -v
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.engine import BacktestConfig, BacktestEngine
from core.data_collector import parse_ticker_payload
from core.storage import load_candles
from core.strategy_rp import TradeSignal


# ---------------------------------------------------------------------------
# 1. Ticker Parsing
# ---------------------------------------------------------------------------

def test_ticker_parsing_quotes_and_oi():
    sample = {
        "mark_price": "1615.325",
        "spot_price": "1616.33",
        "volume": 197901.17,
        "oi_contracts": "2040311",
        "oi": "20403.11",
        "funding_rate": "-0.003959",
        "close": 1615.3,
        "quotes": {
            "best_bid": "1615.3",
            "best_ask": "1615.4",
        },
    }
    parsed = parse_ticker_payload("ETHUSD", sample)
    assert parsed["best_bid"] == pytest.approx(1615.3)
    assert parsed["best_ask"] == pytest.approx(1615.4)
    assert parsed["open_interest"] == pytest.approx(2040311.0)
    assert parsed["funding_rate"] == pytest.approx(-0.003959)
    assert parsed["mark_price"] == pytest.approx(1615.325)
    assert parsed["spot_price"] == pytest.approx(1616.33)
    assert parsed["volume_24h"] == pytest.approx(197901.17)


# ---------------------------------------------------------------------------
# 2. Fee Deduction Accuracy (0.10% round-trip taker fee)
# ---------------------------------------------------------------------------

def test_fee_deduction_accuracy():
    """
    Enter LONG 1 unit at $1000, exit flat at $1000 with 0 slippage and 0.05% taker fee per side.
    Round-trip taker fee must equal 0.10% of $1000 notional = $1.00.
    """
    times = [1700000000, 1700000900, 1700001800]
    df = pd.DataFrame(
        {
            "open": [1000.0, 1000.0, 1000.0],
            "high": [1005.0, 1005.0, 1005.0],
            "low": [995.0, 995.0, 995.0],
            "close": [1000.0, 1000.0, 1000.0],
            "volume": [100.0, 100.0, 100.0],
        },
        index=pd.Index(times, name="time"),
    )
    sig = TradeSignal(
        timestamp=times[0],
        datetime="2023-11-14T22:13:20+00:00",
        side="LONG",
        entry_price=1000.0,
        stop_loss=900.0,   # risk_unit = 100 -> 1% of 10000 = 100 -> qty = 1
        take_profit=1250.0,
        contracts=1,
        risk_reward=2.5,
        session="OFF_PEAK",
        reason="Fee test",
    )

    cfg = BacktestConfig(
        initial_capital=10000.0,
        risk_per_trade_pct=1.0,
        sl_mode="intrabar",
        taker_fee=0.0005,
        slippage_pct=0.0,
        deduct_gst=False,
    )
    res = BacktestEngine(cfg).simulate_from_signals(df, [sig])
    assert len(res.trades) == 1
    tr = res.trades[0]
    assert tr["contracts"] == 1
    assert tr["gross_pnl"] == pytest.approx(0.0, abs=1e-6)
    assert tr["fees"] == pytest.approx(1.0, abs=1e-6)
    assert tr["net_pnl"] == pytest.approx(-1.0, abs=1e-6)
    assert res.metrics["final_equity"] == pytest.approx(9999.0, abs=1e-6)


# ---------------------------------------------------------------------------
# 3. Candle-Close vs Intrabar SL on Synthetic Wick Sweep
# ---------------------------------------------------------------------------

def test_candle_close_vs_intrabar_sl_on_wick_sweep():
    """
    On a stop-hunt wick below SL (above 2x catastrophic SL) that closes back
    above SL and later hits TP, intrabar must stop out while candle_close wins.
    """
    times = [1700000000, 1700000900, 1700001800]
    df = pd.DataFrame(
        {
            "open":  [1000.0, 999.0, 997.0],
            "high":  [1001.0, 1002.0, 1030.0],
            "low":   [998.0,  985.0,  995.0],   # Bar 1 wicks to 985 (< SL 990, > CatSL 980)
            "close": [1000.0, 996.0,  1026.0],  # Bar 1 closes 996 (> SL 990); Bar 2 hits TP 1025
            "volume": [100.0, 200.0, 300.0],
        },
        index=pd.Index(times, name="time"),
    )
    sig = TradeSignal(
        timestamp=times[0],
        datetime="2023-11-14T22:13:20+00:00",
        side="LONG",
        entry_price=1000.0,
        stop_loss=990.0,
        take_profit=1025.0,
        contracts=10,
        risk_reward=2.5,
        session="LONDON",
        reason="Wick sweep test",
    )

    res_intrabar = BacktestEngine(
        BacktestConfig(sl_mode="intrabar", slippage_pct=0.0, taker_fee=0.0005)
    ).simulate_from_signals(df, [sig])

    res_close = BacktestEngine(
        BacktestConfig(sl_mode="candle_close", slippage_pct=0.0, taker_fee=0.0005)
    ).simulate_from_signals(df, [sig])

    assert res_intrabar.trades[0]["exit_reason"] == "SL_INTRABAR"
    assert res_intrabar.trades[0]["net_pnl"] < 0

    assert res_close.trades[0]["exit_reason"] == "TP_HIT"
    assert res_close.trades[0]["net_pnl"] > 0


# ---------------------------------------------------------------------------
# 4. Equity Curve Consistency on 30-Day ETHUSD Data
# ---------------------------------------------------------------------------

def test_equity_curve_consistency():
    df = load_candles("ETHUSD", "15m")
    assert not df.empty

    for mode in ("candle_close", "intrabar"):
        cfg = BacktestConfig(initial_capital=10000.0, risk_per_trade_pct=1.0, sl_mode=mode)
        res = BacktestEngine(cfg).run(df)

        sum_net_pnl = sum(t["net_pnl"] for t in res.trades)
        expected_final = cfg.initial_capital + sum_net_pnl
        assert res.metrics["final_equity"] == pytest.approx(expected_final, abs=0.05)
        assert res.equity_curve[-1]["equity"] == pytest.approx(res.metrics["final_equity"], abs=0.05)

        for t in res.trades:
            assert t["mfe_r"] >= 0.0
            assert t["mae_r"] >= 0.0


# ---------------------------------------------------------------------------
# 5. FastAPI Backtest & Pruning Endpoints
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_backtest_and_pruning_endpoints():
    import httpx
    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_bt = await client.post(
            "/api/backtest/run",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "initial_capital": 10000.0,
                "risk_per_trade_pct": 1.0,
                "sl_mode": "candle_close",
            },
        )
        assert r_bt.status_code == 200
        bt_resp = r_bt.json()
        assert bt_resp["symbol"] == "ETHUSD"
        assert "metrics" in bt_resp
        assert "equity_curve" in bt_resp
        assert "trades" in bt_resp

        r_pm = await client.get("/api/backtest/pruning-matrix/ETHUSD?resolution=15m")
        assert r_pm.status_code == 200
        pm_resp = r_pm.json()
        assert pm_resp["total_variants"] == 36
        counts = pm_resp["counts"]
        assert counts["KEEP"] + counts["WATCH"] + counts["DROP"] == 36
        for v in pm_resp["variants"]:
            assert v["status"] in ("KEEP", "WATCH", "DROP")


# ---------------------------------------------------------------------------
# 6. Immutable Closed-Candle Backtests (Drop Unclosed Live Candle)
# ---------------------------------------------------------------------------

def test_backtest_drops_unclosed_live_candle():
    """
    BacktestEngine.run and prepare_simulation_cache must drop the final bar if
    now_utc < bar_open_utc + resolution_seconds so EOD_CLOSE PnL stays immutable
    across forming live ticks.
    """
    df_real = load_candles("ETHUSD", "15m")
    if df_real.empty or len(df_real) < 120:
        pytest.skip("ETHUSD 15m dataset not populated")

    base_df = df_real.iloc[-150:].copy()
    last_closed_ts = int(base_df.index[-1])
    # Append a synthetic currently forming (unclosed) 15m bar right at current UTC window
    res_secs = 900
    forming_open = (int(time.time()) // res_secs) * res_secs
    if forming_open <= last_closed_ts:
        forming_open = last_closed_ts + res_secs

    live_tick_v1 = pd.DataFrame(
        {"open": [1650.0], "high": [1665.0], "low": [1640.0], "close": [1642.0], "volume": [50.0]},
        index=pd.Index([forming_open], name="time"),
    )
    live_tick_v2 = pd.DataFrame(
        {"open": [1650.0], "high": [1790.0], "low": [1640.0], "close": [1785.0], "volume": [99.0]},
        index=pd.Index([forming_open], name="time"),
    )
    df_v1 = pd.concat([base_df, live_tick_v1])
    df_v2 = pd.concat([base_df, live_tick_v2])

    now_mid_bar = float(forming_open + 120)
    cache_v1 = BacktestEngine.prepare_simulation_cache(df_v1, resolution="15m", now_utc=now_mid_bar)
    assert cache_v1["n_bars"] == len(base_df)
    assert int(cache_v1["timestamps"][-1]) == last_closed_ts

    cfg = BacktestConfig(initial_capital=10000.0, strategy="rp-strategy", sl_mode="candle_close")
    res_base = BacktestEngine(cfg).run(base_df, resolution="15m", now_utc=now_mid_bar)
    res_v1 = BacktestEngine(cfg).run(df_v1, resolution="15m", now_utc=now_mid_bar)
    res_v2 = BacktestEngine(cfg).run(df_v2, resolution="15m", now_utc=now_mid_bar)

    assert res_v1.metrics["final_equity"] == res_base.metrics["final_equity"]
    assert res_v2.metrics["final_equity"] == res_base.metrics["final_equity"]
    assert res_v1.trades == res_v2.trades == res_base.trades


# ---------------------------------------------------------------------------
# 7. Fixed Margin Sizing, High-Leverage Liquidation & Dataset Window Metadata
# ---------------------------------------------------------------------------

def test_fixed_margin_sizing_and_isolated_liquidation():
    """
    With fixed_margin_usd=100 at 200x leverage on ETHUSD (entry=2000, MMR=0.0025):
      • qty = floor(100 * 200 / 2000) = 10
      • liq_px = 2000 * (1 - 1/200 + 0.0025) = 1995.0
      • When bar_low breaches 1995.0 before SL (1980.0), exit_reason must be LIQUIDATED.
    """
    times = [1700000000, 1700000900, 1700001800]
    df = pd.DataFrame(
        {
            "open": [2000.0, 2000.0, 2000.0],
            "high": [2002.0, 2001.0, 2040.0],
            "low": [1998.0, 1992.0, 1998.0],
            "close": [2000.0, 1997.0, 2035.0],
            "volume": [100.0, 100.0, 100.0],
        },
        index=pd.Index(times, name="time"),
    )
    sig = TradeSignal(
        timestamp=times[0],
        datetime="2023-11-14T22:13:20+00:00",
        side="LONG",
        entry_price=2000.0,
        stop_loss=1980.0,
        take_profit=2050.0,
        contracts=1,
        risk_reward=2.5,
        session="LONDON",
        reason="Fixed margin + 200x liq test",
    )
    bt_cfg = BacktestConfig(
        initial_capital=500.0,
        symbol="ETHUSD",
        leverage=200,
        fixed_margin_usd=100.0,
        sl_mode="intrabar",
        slippage_pct=0.0,
        taker_fee=0.0005,
    )
    res = BacktestEngine(bt_cfg).simulate_from_signals(df, [sig])
    assert len(res.trades) == 1
    tr = res.trades[0]
    assert tr["contracts"] == 10
    assert tr["leverage"] == 200.0
    assert tr["margin_used_usd"] == pytest.approx(100.0, abs=0.01)
    assert tr["liquidation_price"] == pytest.approx(1995.0, abs=0.01)
    assert tr["exit_reason"] == "LIQUIDATED"
    assert tr["exit_price"] == pytest.approx(1995.0, abs=0.01)


@pytest.mark.asyncio
async def test_api_backtest_leverage_and_dataset_window_metadata():
    import httpx
    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_bt = await client.post(
            "/api/backtest/run",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "strategy": "rp-strategy",
                "initial_capital": 500.0,
                "leverage": 25,
                "fixed_margin_usd": 50.0,
                "include_validation": False,
            },
        )
        assert r_bt.status_code == 200
        data = r_bt.json()
        assert data["dataset_start_ist"].endswith("IST")
        assert data["dataset_end_ist"].endswith("IST")
        assert data["closed_bars_count"] > 100
        assert data["config"]["leverage"] == 25
        assert data["config"]["fixed_margin_usd"] == 50.0


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
