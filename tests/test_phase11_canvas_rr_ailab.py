"""
Quant Hydra — Phase 11 Verification Suite (Canvas / Persistence, Dynamic R:R, AI Strategy Lab)
===============================================================================================
Verifies:
  1. SQLite & FastAPI Workspace Persistence (`/api/workspace/state` GET/PUT round-trip)
  2. Dynamic R:R Freedom (no rigid min R:R rejection) + Multi-Tier TP1/TP2/TP3 (1:2..1:16+)
     + Adaptive 0.5R / 1.0R / 2.0R Risk Scaling + BacktestEngine partial exits & BE/trail
  3. AI Strategy Lab 9 Agents, Multi-Asset/Multi-TF diagnostics (including XAUUSD -> XAUTUSD),
     5 Regimes, 6 SL Root Causes + 5 TP Drivers, and Versioned Upgrade Persistence (v1 -> v2)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from backend.ai_strategy_agents import (
    AI_AGENT_SPECS,
    REGIME_FIVE_BUCKETS,
    SL_AUTOPSY_CAUSES,
    TP_SUCCESS_DRIVERS,
    list_ai_agents,
    run_ai_lab_suite,
)
from backtest.engine import BacktestConfig, BacktestEngine
from core.storage import (
    get_workspace_state_sync,
    save_workspace_state_sync,
)
from core.strategies.base import TradeSignal, compute_dynamic_sl_tp_tiers
from risk.gatekeeper import (
    RiskGatekeeper,
    compute_adaptive_risk_profile,
    evaluate_trend_is_our_friend,
)


def test_workspace_state_persistence_and_api(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "ws_test.db"
    sample_state = {
        "version": 2,
        "updated_at": 1796181000000,
        "symbol": "BTCUSD",
        "resolution": "1h",
        "activeIndicators": [
            {"uid": "ema_20", "id": "ema_20", "name": "EMA 20", "pane": "overlay", "visible": False, "color": "#FF9800", "params": {"length": 20}},
            {"uid": "rsi", "id": "rsi", "name": "RSI (14)", "pane": "oscillator", "visible": True, "color": "#7E57C2", "params": {"length": 14}},
        ],
        "panels": {
            "indicatorsCollapsed": True,
            "radarCollapsed": True,
            "votesOpen": False,
            "patternsDrawerOpen": False,
            "subPaneHeights": {"rsi": 190},
        },
    }
    saved = save_workspace_state_sync(sample_state, workspace_id="test_ws", db_path=db_file)
    assert saved["workspace_id"] == "test_ws"

    loaded = get_workspace_state_sync(workspace_id="test_ws", db_path=db_file)
    assert loaded["found"] is True
    assert loaded["state"]["symbol"] == "BTCUSD"
    assert loaded["state"]["activeIndicators"][0]["visible"] is False
    assert loaded["state"]["panels"]["radarCollapsed"] is True
    assert loaded["state"]["panels"]["subPaneHeights"]["rsi"] == 190

    monkeypatch.setattr("core.storage._SQLITE_DB", db_file)
    client = TestClient(api_main.app)
    r_put = client.put(
        "/api/workspace/state",
        json={"workspace_id": "api_ws", "updated_at": 1796182000000, "state": sample_state},
    )
    assert r_put.status_code == 200
    r_get = client.get("/api/workspace/state?workspace_id=api_ws")
    assert r_get.status_code == 200
    res_json = r_get.json()
    assert res_json["found"] is True
    assert res_json["state"]["resolution"] == "1h"
    assert res_json["state"]["activeIndicators"][0]["visible"] is False
    json.dumps(res_json, allow_nan=False)


def test_dynamic_rr_freedom_tiers_and_adaptive_risk():
    # Default RiskGatekeeper allows low-RR structural trades when R:R freedom active
    gk = RiskGatekeeper()
    assert gk.min_rr_ratio == 0.0

    # No hard-coded R:R veto on Tier 1 or Tier 2 setups
    dec_t1 = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BULLISH",
        h1_bias="BULLISH",
        m15_bias="BULLISH",
        adx_14=24.0,
        rr_ratio=1.25,
        raw_probability=70.0,
        account_equity=2000.0,
        entry_price=2000.0,
        stop_loss=1980.0,
    )
    assert dec_t1.approved is True
    assert dec_t1.trend_tier == "FULL_TREND_ALIGNED"

    # Dynamic 50%/30%/20% TP1 / TP2 / TP3 ladder with timeframe caps (6R intraday / 10R HTF)
    tiers = compute_dynamic_sl_tp_tiers(
        entry=2000.0,
        side="LONG",
        atr=12.0,
        structural_stop=1984.0,
        internal_pools=(2042.0,),
        session_pools=(2090.0,),
        external_pools=(2260.0,),
        adx_14=28.0,
        htf_aligned=True,
        resolution="15m",
    )
    assert tiers is not None
    assert tiers["stop_loss"] < 2000.0
    assert tiers["tp1_price"] < tiers["tp2_price"] < tiers["tp3_price"]
    assert tiers["tp1_pct"] == 50 and tiers["tp2_pct"] == 30 and tiers["tp3_pct"] == 20
    assert 1.8 <= tiers["tp1_rr"] <= 2.5
    assert 3.0 <= tiers["tp2_rr"] <= 4.0
    assert tiers["tp3_rr"] <= 6.0
    assert abs(tiers["take_profit"] - 2000.0) <= 4.0 * 12.0 + 1e-6

    tiers_htf = compute_dynamic_sl_tp_tiers(
        entry=2000.0,
        side="LONG",
        atr=12.0,
        structural_stop=1984.0,
        internal_pools=(2042.0,),
        session_pools=(2060.0,),
        external_pools=(2260.0,),
        adx_14=28.0,
        htf_aligned=True,
        resolution="1h",
    )
    assert tiers_htf is not None
    assert tiers_htf["tp3_rr"] <= 10.0
    assert abs(tiers_htf["take_profit"] - 2000.0) <= 6.0 * 12.0 + 1e-6

    # Adaptive 2.0R High-Conviction vs 1.0R Standard vs 0.5R Defensive
    high_conv = compute_adaptive_risk_profile(
        symbol="ETHUSD",
        side="LONG",
        base_risk_pct=1.0,
        confluence_pct=84.0,
        h4_bias="BULLISH",
        h1_bias="BULLISH",
        volume_ratio=1.45,
        is_danger_window=False,
        volatility_regime="Normal",
    )
    assert high_conv["risk_r_multiplier"] == 2.0
    assert high_conv["risk_mode_label"] == "2.0R HIGH-CONVICTION"

    std = compute_adaptive_risk_profile(
        symbol="ETHUSD",
        side="LONG",
        base_risk_pct=1.0,
        confluence_pct=70.0,
        h4_bias="BULLISH",
        h1_bias="NEUTRAL",
        volume_ratio=1.1,
        is_danger_window=False,
        volatility_regime="Normal",
    )
    assert std["risk_r_multiplier"] == 1.0
    assert std["risk_mode_label"] == "1.0R STANDARD"

    defensive_news = compute_adaptive_risk_profile(
        symbol="ETHUSD",
        side="LONG",
        base_risk_pct=1.0,
        confluence_pct=88.0,
        h4_bias="BULLISH",
        h1_bias="BULLISH",
        volume_ratio=1.5,
        is_danger_window=True,
        volatility_regime="Normal",
    )
    assert defensive_news["risk_r_multiplier"] == 0.5
    assert defensive_news["risk_mode_label"] == "0.5R DEFENSIVE"


def test_backtest_engine_partial_tp_be_and_trail():
    n = 30
    ts = np.arange(1_700_000_000, 1_700_000_000 + n * 900, 900, dtype=np.int64)
    opens = np.full(n, 100.0)
    highs = np.full(n, 101.0)
    lows = np.full(n, 99.0)
    closes = np.full(n, 100.0)
    # Bar 6 hits TP1 (105), Bar 10 hits TP2 (110), Bar 15 hits TP3 (120)
    highs[6], closes[6] = 105.5, 104.5
    lows[7:16] = 104.0
    highs[7:16] = 108.0
    closes[7:16] = 106.5
    highs[10], closes[10] = 110.5, 109.0
    highs[11:16] = 115.0
    lows[11:16] = 108.0
    closes[11:16] = 112.0
    highs[15], closes[15] = 121.0, 119.5

    df = pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": np.full(n, 500.0),
        },
        index=ts,
    )
    sig = TradeSignal(
        timestamp=int(ts[2]),
        datetime="2026-12-01T00:00:00+00:00",
        side="LONG",
        entry_price=100.0,
        stop_loss=98.0,
        take_profit=120.0,
        contracts=10,
        risk_reward=10.0,
        session="LONDON",
        reason="Dynamic Ladder Test",
        strategy="rp-strategy",
        alpha_score=85,
        metadata={"tp1_price": 105.0, "tp2_price": 110.0, "tp3_price": 120.0},
    )
    eng = BacktestEngine(BacktestConfig(initial_capital=10000.0, risk_per_trade_pct=1.0, slippage_pct=0.0, dynamic_tp_tiers=True))
    res = eng.simulate_from_signals(df, [sig], now_utc=float(ts[-1] + 2000))
    assert res.metrics["total_trades"] == 1
    tr = res.trades[0]
    assert tr["exit_reason"] == "TP_HIT"
    assert tr["net_pnl"] > 0
    assert abs((res.metrics["final_equity"] - 10000.0) - tr["net_pnl"]) < 0.05
    json.dumps(res.to_dict(), allow_nan=False)


def test_ai_strategy_lab_9_agents_autopsy_and_upgrade(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "ai_lab_test.db"
    monkeypatch.setattr("core.storage._SQLITE_DB", db_file)

    assert len(AI_AGENT_SPECS) == 11
    agents = list_ai_agents("ETHUSD")
    assert len(agents) == 11
    expected_ids = {
        "rp-strategy",
        "qhs-strategy",
        "brad-goh-market-structure",
        "tori-trendlines",
        "validated-sd",
        "liquidity-targeting",
        "session-orb",
        "wyckoff-cycle",
        "donchian-breakout",
        "trend-join",
        "retracement_finder",
    }
    assert {a["strategy_id"] for a in agents} == expected_ids

    # Test single run + XAUUSD alias + 4h resampling fallback
    res_xau = run_ai_lab_suite(strategy_id="rp-strategy", symbol="XAUUSD", resolution="4h", lookback_days=60)
    assert res_xau["symbol"] == "XAUTUSD"
    assert len(res_xau["reports"]) == 1
    rep = res_xau["reports"][0]
    assert {r["regime"] for r in rep["regime_breakdown"]} == set(REGIME_FIVE_BUCKETS)
    assert set(rep["sl_causes"].keys()) == set(SL_AUTOPSY_CAUSES)
    assert set(rep["tp_drivers"].keys()) == set(TP_SUCCESS_DRIVERS)
    json.dumps(res_xau, allow_nan=False)

    # Full FastAPI endpoints + v1 -> v2 versioned upgrade
    client = TestClient(api_main.app)
    r_agents = client.get("/api/ai-lab/agents?symbol=ETHUSD")
    assert r_agents.status_code == 200
    assert len(r_agents.json()["agents"]) == 11

    r_run = client.post(
        "/api/ai-lab/run",
        json={"strategy_id": "brad-goh-market-structure", "symbol": "ETHUSD", "resolution": "15m", "lookback_days": 30},
    )
    assert r_run.status_code == 200
    run_payload = r_run.json()
    assert len(run_payload["reports"]) == 1
    assert run_payload["reports"][0]["version"] == 1
    json.dumps(run_payload, allow_nan=False)

    r_up = client.post(
        "/api/ai-lab/apply-upgrade",
        json={"strategy_id": "brad-goh-market-structure", "symbol": "ETHUSD", "resolution": "15m", "lookback_days": 30},
    )
    assert r_up.status_code == 200
    up_payload = r_up.json()
    assert up_payload["version"] == 2
    assert "oos_before" in up_payload and "oos_after" in up_payload
    assert up_payload["oos_after"]["trades"] > 0
    json.dumps(up_payload, allow_nan=False)

    # Verify BTCUSD 1H Liquidity Targeting preserves OOS trades and avoids PF -> 0.00 collapse
    r_btc = client.post(
        "/api/ai-lab/run",
        json={"strategy_id": "liquidity-targeting", "symbol": "BTCUSD", "resolution": "1h", "lookback_days": 90},
    )
    assert r_btc.status_code == 200
    btc_rep = r_btc.json()["reports"][0]
    assert btc_rep["oos_comparison"]["after"]["trades"] > 0
    assert btc_rep["oos_comparison"]["after"]["pf"] >= btc_rep["oos_comparison"]["before"]["pf"]
    json.dumps(btc_rep, allow_nan=False)
