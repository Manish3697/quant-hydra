"""
Quant Hydra — Phase 9 Test Suite (Tasks 1–4)
=============================================
Verifies:
  1. Strategy pruning (7 dead/losing detectors deleted & rejected by registry)
  2. Empirical Strategy Survival Gate (PF>=1.35, NetPnL>0, Trades>=30, Sharpe Decay>=0.50, MC DD<=30%)
  3. Research filters (EMA-200, Z-Score(20), IBS exhaustion filter, ln(Vol/MA20)) & causality
  4. Execution upgrades (post-exit cooldown, inverse-vol sizing, 3-loss 50% step-down)
  5. Full TradingView indicator suite (`backend/indicators.py`) with zero NaN/Inf
  6. ATR(14)-normalized candlestick patterns (`backend/candlestick_patterns.py`) + High-Confluence filter
  7. Live FastAPI contracts (`/api/indicators/compute`, `/api/indicators/{symbol}`, `/api/patterns/{symbol}`, `/api/backtest/run`)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.candlestick_patterns import PATTERN_CATALOG, detect_candlestick_patterns
from backend.indicators import INDICATOR_CATALOG, compute_indicators_payload
from backtest.engine import BacktestConfig, BacktestEngine
from backtest.evolution_agents import EVOLUTION_STRATEGY_IDS
from backtest.quant_math import evaluate_strategy_survival_gate
from core.features import compute_features
from core.storage import load_candles
from core.strategies import EXTENDED_STRATEGY_NAMES, STRATEGY_NAMES, TradeSignal, get_strategy
from core.strategies.base import apply_research_filters


# ---------------------------------------------------------------------------
# 1. Strategy Pruning Verification
# ---------------------------------------------------------------------------

def test_pruned_strategies_permanently_removed():
    removed = [
        "tori-trades-trendline-strategy",
        "wyckoff-market-analysis",
        "validated-sd-25r",
        "liquidity-targeting",
        "dlc-mechanical",
        "donchian-breakout",
        "trend-join",
    ]
    for dead_id in removed:
        assert dead_id not in STRATEGY_NAMES
        assert dead_id not in EXTENDED_STRATEGY_NAMES
        with pytest.raises(ValueError):
            get_strategy(dead_id)

    assert STRATEGY_NAMES == [
        "rp-strategy",
        "brad-goh-market-structure",
        "session-orb",
        "retracement_finder",
    ]
    assert EVOLUTION_STRATEGY_IDS == [
        "rp_strategy",
        "brad_goh_structure",
        "session_orb",
    ]


# ---------------------------------------------------------------------------
# 2. Strategy Survival Gate Verification
# ---------------------------------------------------------------------------

def test_strategy_survival_gate_all_thresholds():
    passing = evaluate_strategy_survival_gate(
        profit_factor=1.65,
        net_pnl_usd=1250.0,
        total_trades=42,
        oos_sharpe=1.10,
        is_sharpe=1.80,
        mc_p95_max_dd_pct=18.5,
    )
    assert passing["passed"] is True
    assert passing["reasons"] == []
    assert passing["metrics"]["oos_is_sharpe_decay"] == pytest.approx(1.10 / 1.80, rel=1e-3)

    # Reject on each threshold
    assert evaluate_strategy_survival_gate(profit_factor=1.25, net_pnl_usd=400.0, total_trades=45, oos_sharpe=1.0, is_sharpe=1.5, mc_p95_max_dd_pct=12.0)["passed"] is False
    assert evaluate_strategy_survival_gate(profit_factor=1.50, net_pnl_usd=-10.0, total_trades=45, oos_sharpe=1.0, is_sharpe=1.5, mc_p95_max_dd_pct=12.0)["passed"] is False
    assert evaluate_strategy_survival_gate(profit_factor=1.50, net_pnl_usd=400.0, total_trades=22, oos_sharpe=1.0, is_sharpe=1.5, mc_p95_max_dd_pct=12.0)["passed"] is False
    assert evaluate_strategy_survival_gate(profit_factor=1.50, net_pnl_usd=400.0, total_trades=45, oos_sharpe=0.5, is_sharpe=1.5, mc_p95_max_dd_pct=12.0)["passed"] is False
    assert evaluate_strategy_survival_gate(profit_factor=1.50, net_pnl_usd=400.0, total_trades=45, oos_sharpe=1.0, is_sharpe=1.5, mc_p95_max_dd_pct=34.0)["passed"] is False


# ---------------------------------------------------------------------------
# 3. Research Filters (EMA-200, Z-Score, IBS, Log Vol) + Zero Look-Ahead
# ---------------------------------------------------------------------------

def test_research_features_causality_and_filters():
    df_eth = load_candles("ETHUSD", "15m").iloc[-400:]
    df_full = compute_features(df_eth)
    df_trim = compute_features(df_eth.iloc[:-10])

    for col in ("ema_200", "zscore_20", "ibs", "log_vol_ratio"):
        assert col in df_full.columns
        s_full = df_full[col].iloc[:-10].dropna()
        s_trim = df_trim[col].dropna()
        common = s_full.index.intersection(s_trim.index)
        assert len(common) > 100
        assert np.allclose(s_full.loc[common], s_trim.loc[common], atol=1e-6)

    # Synthetic signal filter tests
    ts0 = int(df_full.index[-1])
    base_sig = TradeSignal(
        timestamp=ts0,
        datetime="2026-11-30T10:00:00+00:00",
        side="LONG",
        entry_price=2000.0,
        stop_loss=1970.0,
        take_profit=2075.0,
        risk_reward=2.5,
        contracts=10,
        alpha_score=80,
        session="LONDON",
        strategy="rp-strategy",
        reason="test",
    )

    df_test = df_full.copy()
    df_test.loc[ts0, "close"] = 2000.0
    df_test.loc[ts0, "ema_200"] = 1950.0
    df_test.loc[ts0, "zscore_20"] = 0.5
    df_test.loc[ts0, "ibs"] = 0.55
    df_test.loc[ts0, "log_vol_ratio"] = 0.25

    assert len(apply_research_filters([base_sig], df_test)) == 1

    # IBS > 0.85 blocks LONG exhaustion
    df_bad = df_test.copy()
    df_bad.loc[ts0, "ibs"] = 0.90
    assert len(apply_research_filters([base_sig], df_bad)) == 0

    # IBS < 0.15 blocks SHORT exhaustion
    short_sig = TradeSignal(
        timestamp=ts0,
        datetime="2026-11-30T10:00:00+00:00",
        side="SHORT",
        entry_price=1900.0,
        stop_loss=1930.0,
        take_profit=1825.0,
        risk_reward=2.5,
        contracts=10,
        alpha_score=80,
        session="LONDON",
        strategy="rp-strategy",
        reason="test",
    )
    df_bad_s = df_test.copy()
    df_bad_s.loc[ts0, "close"] = 1900.0
    df_bad_s.loc[ts0, "ibs"] = 0.10
    assert len(apply_research_filters([short_sig], df_bad_s)) == 0

    # Negative log volume ratio blocked when enabled
    df_lowvol = df_test.copy()
    df_lowvol.loc[ts0, "log_vol_ratio"] = -0.35
    assert len(apply_research_filters([base_sig], df_lowvol)) == 0


# ---------------------------------------------------------------------------
# 4. Execution Upgrades (Cooldown, Inverse Vol Sizing, 3-Loss Step-Down)
# ---------------------------------------------------------------------------

def test_execution_cooldown_and_loss_streak_throttle():
    # Build deterministic 80-bar OHLCV frame where consecutive SL hits occur
    n = 80
    ts = np.arange(1_700_000_000, 1_700_000_000 + n * 900, 900, dtype=np.int64)
    opens = np.full(n, 2000.0)
    highs = np.full(n, 2005.0)
    lows = np.full(n, 1995.0)
    closes = np.full(n, 2000.0)
    vols = np.full(n, 500.0)

    # Trigger immediate SL hits on bars 5, 11, 17, 23 (LONG SL=1980, bar+1 low drops to 1970)
    for b in (5, 11, 17, 23):
        lows[b + 1] = 1970.0
        closes[b + 1] = 1975.0

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(ts, name="timestamp"),
    )

    sigs = [
        TradeSignal(
            timestamp=int(ts[b]),
            datetime="2026-11-30T00:00:00+00:00",
            side="LONG",
            entry_price=2000.0,
            stop_loss=1980.0,
            take_profit=2050.0,
            risk_reward=2.5,
            contracts=10,
            alpha_score=75,
            session="LONDON",
            strategy="rp-strategy",
            reason="cooldown-streak-test",
        )
        for b in (5, 7, 11, 17, 23)  # bar 7 is within 4-bar cooldown after bar 6 exit!
    ]

    cfg = BacktestConfig(
        initial_capital=10000.0,
        risk_per_trade_pct=1.0,
        sl_mode="intrabar",
        strategy="rp-strategy",
        symbol="ETHUSD",
        slippage_pct=0.0,
        cooldown_bars=4,
        use_research_filters=False,
        inverse_vol_sizing=False,
        loss_streak_throttle=True,
    )
    res = BacktestEngine(cfg).simulate_from_signals(df, sigs, include_equity_curve=True)
    # Bar 7 should be blocked by cooldown (4 bars after bar 6 exit = bar 10)
    assert len(res.trades) == 4
    # Trade 4 (at bar 23) follows 3 consecutive losses -> risk halved from ~1% to ~0.5%
    t0_risk = abs(res.trades[0]["net_pnl"])
    t3_risk = abs(res.trades[3]["net_pnl"])
    assert t3_risk < t0_risk * 0.65


# ---------------------------------------------------------------------------
# 5. Full Technical Indicator Suite (Task 3)
# ---------------------------------------------------------------------------

def test_all_indicators_computed_cleanly_no_nan():
    df_eth = load_candles("ETHUSD", "15m").iloc[-350:]
    specs = [{"id": item["id"], "params": item["default_params"]} for item in INDICATOR_CATALOG]
    payload = compute_indicators_payload(df_eth, indicators=specs)

    assert payload["count"] == len(df_eth)
    assert len(payload["timestamps"]) == len(df_eth)
    inds = payload["indicators"]

    for item in INDICATOR_CATALOG:
        assert item["id"] in inds, f"Missing indicator {item['id']}"

    # Zero NaN/Inf guarantee
    dumped = json.dumps(payload, allow_nan=False)
    assert len(dumped) > 5000

    # Domain invariants
    bb = inds["bb"]
    valid_bb = [i for i, v in enumerate(bb["upper"]) if v is not None]
    assert len(valid_bb) > 300
    for i in valid_bb:
        assert bb["lower"][i] <= bb["middle"][i] <= bb["upper"][i]

    vpvr = inds["vpvr"]
    assert vpvr["val"] <= vpvr["poc"] <= vpvr["vah"]
    assert len(vpvr["bins"]) == 24

    rsi = inds["rsi"]
    for v in rsi["rsi"]:
        if v is not None:
            assert 0.0 <= v <= 100.0

    mfi = inds["mfi"]
    for v in mfi["mfi"]:
        if v is not None:
            assert 0.0 <= v <= 100.0

    macd = inds["macd"]
    assert set(macd["hist_color"]).issubset({"#26a69a", "#b2dfdb", "#ef5350", "#ffcdd2"})


# ---------------------------------------------------------------------------
# 6. Candlestick Pattern Engine & API Endpoints (Tasks 4 & API)
# ---------------------------------------------------------------------------

def test_candlestick_patterns_synthetic_and_high_confluence():
    n = 60
    ts = np.arange(1_700_000_000, 1_700_000_000 + n * 900, 900, dtype=np.int64)
    # Mild ranging baseline with realistic range so ATR(14) ~= 10
    o = np.full(n, 2000.0)
    h = np.full(n, 2006.0)
    l = np.full(n, 1994.0)
    c = np.full(n, 2001.0)
    v = np.full(n, 1000.0)

    # Bar 25: strong bearish candle, Bar 26: Bullish Engulfing with 2x volume
    o[25], h[25], l[25], c[25], v[25] = 2008.0, 2010.0, 1995.0, 1996.0, 1000.0
    o[26], h[26], l[26], c[26], v[26] = 1995.0, 2014.0, 1994.0, 2012.0, 2400.0

    # Bars 34..36: Morning Star reversal
    o[34], h[34], l[34], c[34], v[34] = 2012.0, 2013.0, 1996.0, 1997.0, 1100.0
    o[35], h[35], l[35], c[35], v[35] = 1996.0, 1998.0, 1993.0, 1995.0, 900.0
    o[36], h[36], l[36], c[36], v[36] = 1996.0, 2015.0, 1995.0, 2013.0, 2200.0

    # Bar 44: Bullish Marubozu with 2x volume
    o[44], h[44], l[44], c[44], v[44] = 2000.0, 2026.0, 1999.0, 2025.0, 2500.0

    df = pd.DataFrame(
        {"open": o, "high": h, "low": l, "close": c, "volume": v},
        index=pd.Index(ts, name="timestamp"),
    )

    res_all = detect_candlestick_patterns(df, high_confluence=False)
    ids_all = {e["id"] for e in res_all["events"]}
    assert "bullish_engulfing" in ids_all
    assert "morning_star" in ids_all
    assert "bullish_marubozu" in ids_all

    # Check non-overlapping primary markers per timestamp
    times = [e["time"] for e in res_all["events"]]
    assert len(times) == len(set(times))

    # High-confluence should keep strictly fewer or equal events
    res_hc = detect_candlestick_patterns(df, high_confluence=True)
    assert res_hc["total_detected"] <= res_all["total_detected"]
    for ev in res_hc["events"]:
        assert ev["is_high_confluence"] is True
        assert ev["volume_ratio"] >= 1.20


@pytest.mark.asyncio
async def test_phase9_api_endpoints_indicators_patterns_backtest():
    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_ind = await client.post(
            "/api/indicators/compute",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "count": 250,
                "indicators": [
                    {"id": "ema_20", "params": {"length": 20}},
                    {"id": "bb", "params": {"length": 20, "std_dev": 2.0}},
                    {"id": "supertrend", "params": {"atr_length": 10, "multiplier": 3.0}},
                    {"id": "ichimoku", "params": {}},
                    {"id": "vpvr", "params": {"bins": 20, "lookback": 150}},
                    {"id": "rsi", "params": {"length": 14}},
                    {"id": "macd", "params": {}},
                ],
            },
        )
        assert r_ind.status_code == 200
        ind_json = r_ind.json()
        assert ind_json["count"] > 100
        assert "bb" in ind_json["indicators"]
        assert "vpvr" in ind_json["indicators"]
        assert "macd" in ind_json["indicators"]

        r_pat = await client.get("/api/patterns/ETHUSD?resolution=15m&count=300&high_confluence=true")
        assert r_pat.status_code == 200
        pat_json = r_pat.json()
        assert "catalog" in pat_json and len(pat_json["catalog"]) == len(PATTERN_CATALOG)
        assert "pattern_stats" in pat_json
        assert "events" in pat_json

        r_bt = await client.post(
            "/api/backtest/run",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "strategy": "rp-strategy",
                "initial_capital": 10000.0,
                "risk_per_trade_pct": 1.0,
                "cooldown_bars": 4,
                "slippage_pct": 0.0010,
                "use_research_filters": True,
                "inverse_vol_sizing": True,
                "loss_streak_throttle": True,
                "include_validation": False,
            },
        )
        assert r_bt.status_code == 200
        bt_json = r_bt.json()
        assert "survival_gate" in bt_json["metrics"]
