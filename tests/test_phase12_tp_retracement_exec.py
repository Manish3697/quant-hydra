"""
Quant Hydra — Phase 12 Tests
=============================
Verifies:
  1. Timeframe ATR primary TP caps (1m/3m/5m <= 2.5*ATR, 15m <= 4.0*ATR, 1h/4h <= 6.0*ATR)
     & 3-tranche exits (50% @ 1:2R + BE +0.1R, 30% @ 1:3-4R, 20% runner @ 6R intraday / 10R HTF)
  2. Retracement Finder strategy (`backend/strategies/retracement_finder.py`):
     BOS -> 0.50-0.705 Fib -> FVG overlap -> internal sweep (without closing past 1.0 Fib)
     -> Engulfing/CVD flip + 1H/4H alignment, overlays, and Confluence Engine weight 2.0
  3. Execution & backtest accuracy: closed-bar eval, 0.08% slippage, 0.05% taker fee + 18% GST,
     and 3-bar post-SL cooldown in both BacktestEngine and PaperBroker.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.confluence_engine import evaluate_confluence
from backend.strategies.retracement_finder import RetracementFinderStrategy
from backtest.engine import BacktestConfig, BacktestEngine
from core.features import compute_features
from core.storage import load_candles
from core.strategies import STRATEGY_NAMES, get_strategy
from core.strategies.base import TradeSignal, compute_dynamic_sl_tp_tiers
from execution.paper_broker import PaperBroker


def test_timeframe_atr_tp_caps_and_3tranche_tiers():
    atr = 20.0
    entry = 2000.0

    for res in ("1m", "3m", "5m"):
        for side, stop in (("LONG", 1982.0), ("SHORT", 2018.0)):
            t = compute_dynamic_sl_tp_tiers(
                entry=entry,
                side=side,
                atr=atr,
                structural_stop=stop,
                resolution=res,
            )
            assert t is not None
            assert abs(t["take_profit"] - entry) <= 2.5 * atr + 1e-6
            assert 1.8 <= t["tp1_rr"] <= 2.5
            assert 3.0 <= t["tp2_rr"] <= 4.0
            assert t["tp3_rr"] <= 6.0
            assert (t["tp1_pct"], t["tp2_pct"], t["tp3_pct"]) == (50, 30, 20)

    t15 = compute_dynamic_sl_tp_tiers(
        entry=entry,
        side="LONG",
        atr=atr,
        structural_stop=1978.0,
        internal_pools=(2065.0,),
        session_pools=(2090.0,),
        external_pools=(2300.0,),
        resolution="15m",
    )
    assert t15 is not None
    assert abs(t15["take_profit"] - entry) <= 4.0 * atr + 1e-6
    assert t15["tp1_rr"] == pytest.approx(2.0, abs=0.05)
    assert 3.0 <= t15["tp2_rr"] <= 4.0
    assert t15["tp3_rr"] <= 6.0

    for res in ("1h", "4h"):
        for side, stop in (("LONG", 1978.0), ("SHORT", 2022.0)):
            t_htf = compute_dynamic_sl_tp_tiers(
                entry=entry,
                side=side,
                atr=atr,
                structural_stop=stop,
                adx_14=30.0,
                htf_aligned=True,
                resolution=res,
            )
            assert t_htf is not None
            assert abs(t_htf["take_profit"] - entry) <= 6.0 * atr + 1e-6
            assert 2.5 <= t_htf["realized_rr"] <= 6.0
            assert t_htf["tp1_rr"] == pytest.approx(2.0, abs=0.05)
            assert t_htf["tp3_rr"] <= 10.0


def test_3tranche_50_30_20_exits_and_be_move():
    # Bar 0 entry LONG @ 1000, SL = 990 (risk=10), TP1=1020 (2R, 50%), TP2=1035 (3.5R, 30%), TP3=1060 (6R, 20%)
    times = [1700000000 + i * 900 for i in range(6)]
    df = pd.DataFrame(
        {
            "open":  [1000.0, 1002.0, 1022.0, 1036.0, 1058.0, 1058.0],
            "high":  [1001.0, 1025.0, 1038.0, 1062.0, 1060.0, 1060.0],
            "low":   [998.0,  1001.0, 1018.0, 1034.0, 1054.0, 1054.0],
            "close": [1000.0, 1022.0, 1036.0, 1058.0, 1058.0, 1058.0],
            "volume": [100.0] * 6,
        },
        index=pd.Index(times, name="timestamp"),
    )
    sig = TradeSignal(
        timestamp=times[0],
        datetime="2023-11-14T22:13:20+00:00",
        side="LONG",
        entry_price=1000.0,
        stop_loss=990.0,
        take_profit=1020.0,
        contracts=10,
        risk_reward=2.0,
        session="OFF_PEAK",
        reason="3-tranche test",
        strategy="rp-strategy",
        metadata={"tp1_price": 1020.0, "tp2_price": 1035.0, "tp3_price": 1060.0},
    )
    cfg = BacktestConfig(
        initial_capital=10000.0,
        risk_per_trade_pct=1.0,
        sl_mode="intrabar",
        slippage_pct=0.0,
        taker_fee=0.0005,
        deduct_gst=True,
        gst_rate=0.18,
        fixed_margin_usd=10000.0,
        leverage=1,
        inverse_vol_sizing=False,
        loss_streak_throttle=False,
        dynamic_risk_scaling=False,
        dynamic_tp_tiers=True,
    )
    res = BacktestEngine(cfg).simulate_from_signals(df, [sig], resolution="15m")
    assert len(res.trades) == 1
    tr = res.trades[0]
    qty = tr["contracts"]
    assert qty == 10
    # 50% @ 1020 (+20*5 = +100), 30% @ 1035 (+35*3 = +105), 20% @ 1060 (+60*2 = +120) -> gross = +325
    assert tr["exit_reason"] == "TP_HIT"
    assert tr["gross_pnl"] == pytest.approx(325.0, abs=1e-4)
    assert tr["gst_usd"] == pytest.approx(tr["fees"] * 0.18, abs=1e-3)
    assert tr["net_pnl"] == pytest.approx(tr["gross_pnl"] - tr["fees_with_gst_usd"], abs=1e-2)
    assert res.metrics["final_equity"] == pytest.approx(10000.0 + tr["net_pnl"], abs=1e-2)

    # Also test SL moved to BE +0.1R after TP1: bar 1 hits TP1 (50%), bar 2 hits 1000.5 < Entry + 0.1R (1001.0) -> BE_SL_HIT
    df_be = pd.DataFrame(
        {
            "open":  [1000.0, 1002.0, 1018.0, 1005.0, 1005.0],
            "high":  [1001.0, 1022.0, 1019.0, 1006.0, 1006.0],
            "low":   [998.0,  1005.0, 1000.5, 1003.0, 1003.0],
            "close": [1000.0, 1018.0, 1003.0, 1004.0, 1004.0],
            "volume": [100.0] * 5,
        },
        index=pd.Index(times[:5], name="timestamp"),
    )
    res_be = BacktestEngine(cfg).simulate_from_signals(df_be, [sig], resolution="15m")
    assert len(res_be.trades) == 1
    assert res_be.trades[0]["exit_reason"] == "BE_SL_HIT"
    assert res_be.trades[0]["exit_price"] == pytest.approx(1001.0, abs=1e-4)


def test_backtest_slippage_0008_gst_and_3bar_post_sl_cooldown():
    cfg_def = BacktestConfig()
    assert cfg_def.slippage_pct == pytest.approx(0.0008)
    assert cfg_def.taker_fee == pytest.approx(0.0005)
    assert cfg_def.gst_rate == pytest.approx(0.18)
    assert cfg_def.deduct_gst is True
    assert cfg_def.post_sl_cooldown_bars == 3

    # Bar 0 enters LONG, bar 2 hits SL -> bars 2, 3, 4 blocked; bar 5 allowed
    times = [1700000000 + i * 900 for i in range(9)]
    df = pd.DataFrame(
        {
            "open":  [1000.0, 1000.0, 995.0, 1000.0, 1000.0, 1000.0, 1002.0, 1004.0, 1005.0],
            "high":  [1002.0, 1002.0, 996.0, 1002.0, 1002.0, 1002.0, 1004.0, 1006.0, 1007.0],
            "low":   [998.0,  998.0,  985.0, 998.0,  998.0,  998.0,  1000.0, 1002.0, 1003.0],
            "close": [1000.0, 1000.0, 988.0, 1000.0, 1000.0, 1000.0, 1002.0, 1004.0, 1005.0],
            "volume": [100.0] * 9,
        },
        index=pd.Index(times, name="timestamp"),
    )
    sigs = [
        TradeSignal(
            timestamp=times[idx],
            datetime=f"2023-11-14T22:{15 + idx}:00+00:00",
            side="LONG",
            entry_price=1000.0,
            stop_loss=990.0,
            take_profit=1020.0,
            contracts=1,
            risk_reward=2.0,
            session="OFF_PEAK",
            reason=f"sig_{idx}",
            strategy="rp-strategy",
        )
        for idx in (0, 3, 4, 5)
    ]
    cfg = BacktestConfig(
        initial_capital=10000.0,
        sl_mode="intrabar",
        slippage_pct=0.0008,
        taker_fee=0.0005,
        deduct_gst=True,
        cooldown_bars=0,
        post_sl_cooldown_bars=3,
        dynamic_tp_tiers=False,
        dynamic_risk_scaling=False,
        inverse_vol_sizing=False,
        loss_streak_throttle=False,
        fixed_margin_usd=1000.0,
        leverage=1,
    )
    res = BacktestEngine(cfg).simulate_from_signals(df, sigs, resolution="15m")
    assert len(res.trades) == 2
    assert res.trades[0]["exit_reason"] == "SL_INTRABAR"
    # Second trade MUST NOT enter at times[3] or times[4]; must wait until times[5] (3 bars post SL exit at idx=2)
    assert res.trades[1]["entry_time"] == times[5]
    assert res.trades[0]["entry_price"] == pytest.approx(1000.8, abs=1e-4)  # 0.08% entry slippage applied


@pytest.mark.asyncio
async def test_paper_broker_slippage_and_post_sl_cooldown(tmp_path: Path):
    broker = PaperBroker(initial_capital=10000.0, sl_mode="intrabar", db_path=tmp_path / "pb_p12.db")
    broker.notifier.token = ""
    broker.notifier.chat_id = ""
    broker.running = True
    assert broker.slippage_pct == pytest.approx(0.0008)
    assert broker.post_sl_cooldown_bars == 3
    assert "retracement_finder" in broker.enabled_strategies
    assert "retracement_finder" in broker.get_status()["available_strategies"]

    df_eth = load_candles("ETHUSD", "15m").iloc[-80:]
    ts_end = int(df_eth.index[-1])
    broker._last_sl_bar_ts["ETHUSD"] = ts_end - 900  # 1 bar ago -> within 3-bar post-SL cooldown
    res_blocked = await broker.evaluate_closed_candle("ETHUSD", df_eth)
    assert res_blocked == []


def _make_synthetic_retracement_df(h1_bias: str = "BULLISH", close_below_fib100: bool = False) -> pd.DataFrame:
    n = 65
    times = [1700000000 + i * 900 for i in range(n)]
    opens = np.full(n, 100.0)
    highs = np.full(n, 101.0)
    lows = np.full(n, 99.0)
    closes = np.full(n, 100.2)
    vols = np.full(n, 500.0)

    # Prior swings up to index 40 around 100-106 -> establish pivot high @ 32 = 106.0, origin low @ 40 = 96.0
    for i in range(42):
        base = 100.0 + np.sin(i * 0.4) * 2.0
        opens[i], closes[i] = base, base + 0.3
        highs[i], lows[i] = base + 1.0, base - 1.0
    # Pivot high at idx 25
    opens[25], highs[25], lows[25], closes[25] = 104.0, 106.0, 103.5, 105.0
    # Origin low at idx 40 (1.0 Fib = 96.0)
    opens[40], highs[40], lows[40], closes[40] = 98.5, 99.0, 96.0, 97.5

    # Bullish BOS impulse 41->47 with clean 3-candle FVG [41, 42, 43] covering ~98.5..104.0 (0.50-0.705 Fib zone!)
    opens[41], highs[41], lows[41], closes[41] = 97.5, 98.5, 96.8, 98.2
    opens[42], highs[42], lows[42], closes[42] = 98.3, 105.0, 98.2, 104.5
    opens[43], highs[43], lows[43], closes[43] = 104.5, 108.0, 104.0, 107.2  # Close > 106.0 -> BOS! FVG = [98.5, 104.0]
    opens[44], highs[44], lows[44], closes[44] = 107.2, 112.0, 106.8, 111.5  # Impulse high = 112.0 => rng=16, 0.50=104.0, 0.618=102.11, 0.705=100.72!

    # Gradual pullback forming internal minor low at idx 46 = 103.2
    opens[45], highs[45], lows[45], closes[45] = 111.0, 111.2, 106.5, 107.0
    opens[46], highs[46], lows[46], closes[46] = 107.0, 107.5, 103.2, 104.5
    opens[47], highs[47], lows[47], closes[47] = 104.5, 105.5, 103.6, 104.2
    # Internal sweep into Fib 0.618-0.705 & FVG overlap [100.72..104.0] at idx 48 (sweeps < 103.2, closes >= 96.0)
    if close_below_fib100:
        opens[48], highs[48], lows[48], closes[48] = 104.0, 104.2, 95.0, 95.5
    else:
        opens[48], highs[48], lows[48], closes[48] = 103.4, 103.8, 101.2, 101.8  # Sweeps 103.2 into OTE/FVG overlap!
    # Confirming Bullish Engulfing + positive CVD flip inside Discount & overlap at idx 49
    opens[49], highs[49], lows[49], closes[49] = 101.7, 103.9, 101.4, 103.7
    vols[49] = 1800.0

    for i in range(50, n):
        opens[i], highs[i], lows[i], closes[i] = 104.6, 106.0, 104.0, 105.5

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(times, name="timestamp"),
    )
    df["atr_14"] = 2.0
    df["adx_14"] = 26.0
    df["h1_bias"] = h1_bias
    df["h4_bias"] = h1_bias
    df["daily_bias"] = h1_bias
    df["session"] = "LONDON"
    df["ema_21"] = df["close"] - 0.5
    df["ema_50"] = df["close"] - 1.2
    df["ema_200"] = df["close"] - 3.0
    df["swing_high_20"] = 112.0
    df["swing_low_20"] = 96.0
    df.attrs["resolution"] = "15m"
    return df


def test_retracement_finder_strategy_and_confluence_weight():
    assert "retracement_finder" in STRATEGY_NAMES
    assert isinstance(get_strategy("retracement_finder"), RetracementFinderStrategy)
    assert isinstance(get_strategy("retracement-finder"), RetracementFinderStrategy)

    df_ok = _make_synthetic_retracement_df(h1_bias="BULLISH", close_below_fib100=False)
    sigs = RetracementFinderStrategy().generate_signals(df_ok)
    assert len(sigs) >= 1
    s0 = sigs[0]
    assert s0.side == "LONG"
    assert abs(s0.take_profit - s0.entry_price) <= 4.0 * 2.0 + 1e-6
    assert "fib_zone" in s0.metadata and "poi_overlap" in s0.metadata

    # Invalidation past 1.0 Fib extreme blocks signal
    df_inv = _make_synthetic_retracement_df(h1_bias="BULLISH", close_below_fib100=True)
    assert RetracementFinderStrategy().generate_signals(df_inv) == []

    # Counter-trend 1H/4H blocks LONG signal
    df_ctr = _make_synthetic_retracement_df(h1_bias="BEARISH", close_below_fib100=False)
    assert RetracementFinderStrategy().generate_signals(df_ctr) == []

    # Real ETHUSD 30d data: signals + overlays + confluence weight 2.0
    df_eth = load_candles("ETHUSD", "15m")
    df_eth.attrs["resolution"] = "15m"
    df_feat = compute_features(df_eth)
    rf = RetracementFinderStrategy()
    eth_sigs = rf.generate_signals(df_feat)
    assert len(eth_sigs) > 0
    ov = rf.get_chart_overlays(df_feat)
    assert (len(ov["lines"]) + len(ov["zones"]) + len(ov["markers"])) > 0

    conf = evaluate_confluence("ETHUSD", df_eth, df_feat=df_feat)
    rf_votes = [v for v in conf["votes"] if "Retracement Finder" in v["name"]]
    assert len(rf_votes) == 1
    assert rf_votes[0]["weight"] == pytest.approx(2.0)
    json.dumps(conf, allow_nan=False)
