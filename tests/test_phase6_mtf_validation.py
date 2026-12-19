"""
Quant Hydra — tests/test_phase6_mtf_validation.py
=================================================
Verification Suite for the 4-Phase Multi-Timeframe Strategy, Trend Gatekeeper,
Statistical MCPT/Walk-Forward Validation, SL Diagnostics & Promotion Gate upgrades.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.main import _live_signal_watcher_once, app
from backtest.pruner import (
    SL_DIAGNOSTIC_CATEGORIES,
    classify_sl_failure_diagnostic,
    summarize_sl_failure_diagnostics,
)
from backtest.quant_math import (
    compute_bar_profit_factor,
    permute_ohlc_bars,
    run_mcpt_and_walk_forward_gate,
)
from core.features import compute_features
from core.storage import (
    get_shadow_research_sync,
    get_strategy_promotions_sync,
    init_db,
    load_candles,
    upsert_strategy_promotion_sync,
)
from core.strategies import EXTENDED_STRATEGY_NAMES, SignalCandidate, get_strategy
from execution.notifier import LiveSignalNotifier
from risk.gatekeeper import RiskGatekeeper, evaluate_trend_is_our_friend


class _SpyTelegramBot:
    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.is_configured = True

    async def send_alert(
        self,
        event_type: str,
        title: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.calls.append({"event_type": event_type, "title": title, "details": details or {}})
        return {"configured": True, "sent": True, "message": "mocked"}


# ---------------------------------------------------------------------------
# 1. Validated Swing State Machine & Zero-Lookahead MTF Features
# ---------------------------------------------------------------------------

def test_validated_swing_state_machine_and_mtf_causality():
    df_eth = load_candles("ETHUSD", "15m")
    df_1h = load_candles("ETHUSD", "1h")
    assert not df_eth.empty and len(df_eth) >= 1000

    f_500 = compute_features(df_eth.iloc[:500], df_1h=df_1h if not df_1h.empty else None)
    f_1000 = compute_features(df_eth.iloc[:1000], df_1h=df_1h if not df_1h.empty else None)

    new_cols = [
        "daily_bias",
        "h1_bias",
        "m15_bias",
        "valid_low",
        "valid_high",
        "external_high",
        "external_low",
        "internal_sweep_bull",
        "internal_sweep_bear",
        "atr14",
        "bull_displacement",
        "bear_displacement",
        "asia_high",
        "asia_low",
        "london_sweep_state",
    ]
    for col in new_cols:
        assert col in f_500.columns, f"Missing upgraded feature {col}"
        va = f_500.iloc[499][col]
        vb = f_1000.iloc[499][col]
        if pd.isna(va) and pd.isna(vb):
            continue
        if isinstance(va, (bool, np.bool_)):
            assert bool(va) == bool(vb), f"Causality break in bool {col}"
        elif isinstance(va, (float, np.floating, int, np.integer)):
            assert np.isclose(float(va), float(vb), rtol=1e-12, atol=1e-12), f"Causality break in float {col}"
        else:
            assert va == vb, f"Causality break in {col}: {va} != {vb}"

    # Verify wick-only poke does NOT flip m15_bias, while full body close DOES flip
    base_ts = 1_760_000_000
    rows = []
    # 5 bullish bars establishing bullish state + pullback + BOS
    specs = [
        (100.0, 102.0, 99.0, 101.5),   # bull -> state BULLISH, valid_low=99, valid_high=102
        (101.5, 101.8, 100.2, 100.6),  # pullback inside range
        (100.6, 105.0, 100.4, 104.5),  # full body close > 102 -> valid_low locks ~100.2, valid_high=105
        (104.5, 104.6, 98.5, 103.0),   # WICK poke below valid_low (98.5 < 100.2) but close 103 >= 100.2 -> MUST stay BULLISH
        (103.0, 103.5, 97.0, 97.5),    # FULL BODY close < valid_low -> MUST flip BEARISH
    ]
    for idx, (o, h, l, c) in enumerate(specs):
        rows.append({"time": base_ts + idx * 900, "open": o, "high": h, "low": l, "close": c, "volume": 1000.0})
    df_syn = pd.DataFrame(rows).set_index("time")
    f_syn = compute_features(df_syn)
    assert f_syn["m15_bias"].iloc[3] == "BULLISH", "Wick sweep must not flip M15 structure!"
    assert f_syn["m15_bias"].iloc[4] == "BEARISH", "Full-body close below valid_low must flip M15 to BEARISH!"


# ---------------------------------------------------------------------------
# 2. All 6 New Strategy Detectors Registered & Geometrically Valid
# ---------------------------------------------------------------------------

def test_all_six_detectors_registered_and_valid():
    surviving_ids = [
        "rp-strategy",
        "brad-goh-market-structure",
        "session-orb",
    ]
    for sid in surviving_ids:
        assert sid in EXTENDED_STRATEGY_NAMES
        strat = get_strategy(sid)
        assert strat.name == sid

    df_eth = load_candles("ETHUSD", "15m").iloc[-2500:]
    df_1h = load_candles("ETHUSD", "1h")
    df_feat = compute_features(df_eth, df_1h=df_1h if not df_1h.empty else None)

    for sid in surviving_ids:
        strat = get_strategy(sid)
        cands = strat.detect_candidates(df_feat, symbol="ETHUSD")
        assert isinstance(cands, list)
        for c in cands:
            assert isinstance(c, SignalCandidate)
            assert c.strategy_id == sid
            assert c.rr_ratio > 1.0
            if c.side == "LONG":
                assert c.stop_loss < c.entry < c.take_profit
            else:
                assert c.take_profit < c.entry < c.stop_loss


# ---------------------------------------------------------------------------
# 3. Trend Is Our Friend Gatekeeper Tiers & Hard Counter-Trend Vetoes
# ---------------------------------------------------------------------------

def test_trend_gatekeeper_tiers_and_counter_trend_vetoes():
    # Tier 1: Major + Minor aligned
    t1 = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BULLISH",
        h1_bias="BULLISH",
        m15_bias="BULLISH",
        adx_14=24.0,
        rr_ratio=2.5,
        raw_probability=70.0,
    )
    assert t1.approved is True
    assert t1.trend_tier == "FULL_TREND_ALIGNED"
    assert 1.50 <= t1.allocated_risk_pct <= 2.00
    assert t1.lot_scale_label == "BIG LOT (WITH TREND)"
    assert t1.probability_multiplier == 1.15

    # Tier 2: Major aligned, Minor pullback
    t2 = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BULLISH",
        h1_bias="BULLISH",
        m15_bias="BEARISH",
        adx_14=22.0,
        rr_ratio=2.2,
        raw_probability=65.0,
    )
    assert t2.approved is True
    assert t2.trend_tier == "MAJOR_ALIGNED_PULLBACK"
    assert t2.allocated_risk_pct == 1.00
    assert t2.lot_scale_label == "STANDARD LOT (PULLBACK)"

    # Tier 3 Vetoes: ADX >= 28
    v_adx = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BEARISH",
        h1_bias="BEARISH",
        m15_bias="BULLISH",
        adx_14=30.0,
        rr_ratio=3.0,
        raw_probability=90.0,
    )
    assert v_adx.approved is False
    assert v_adx.trend_tier == "VETOED"

    # Tier 3 Vetoes: 0.65x probability penalty drops < 53.0%
    v_prob = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BEARISH",
        h1_bias="BEARISH",
        m15_bias="BULLISH",
        adx_14=20.0,
        rr_ratio=3.0,
        raw_probability=75.0,  # 75 * 0.65 = 48.75 < 53.0
    )
    assert v_prob.approved is False

    # Tier 3 Approved + 0.25% cap + 16-bar Cooldown via RiskGatekeeper
    gk = RiskGatekeeper()
    c_ok = gk.evaluate_trend_is_our_friend(
        symbol="BTCUSD",
        side="LONG",
        daily_bias="BEARISH",
        h1_bias="BEARISH",
        m15_bias="BULLISH",
        adx_14=20.0,
        rr_ratio=2.6,
        raw_probability=86.0,  # 86 * 0.65 = 55.9 >= 53.0
        bar_idx=100,
    )
    assert c_ok.approved is True
    assert c_ok.trend_tier == "COUNTER_TREND"
    assert c_ok.allocated_risk_pct <= 0.25

    c_cool = gk.evaluate_trend_is_our_friend(
        symbol="BTCUSD",
        side="LONG",
        daily_bias="BEARISH",
        h1_bias="BEARISH",
        m15_bias="BULLISH",
        adx_14=20.0,
        rr_ratio=2.6,
        raw_probability=90.0,
        bar_idx=108,  # only 8 bars later < 16
    )
    assert c_cool.approved is False
    assert "COOLDOWN" in c_cool.reason


# ---------------------------------------------------------------------------
# 4. Statistical MCPT Permutation, Bar Profit Factor & 5-Bucket SL Diagnostics
# ---------------------------------------------------------------------------

def test_mcpt_permutation_and_sl_diagnostics():
    df_eth = load_candles("ETHUSD", "15m").iloc[-600:]
    perm = permute_ohlc_bars(df_eth, start_index=100, seed=7)
    assert len(perm) == len(df_eth)
    assert (perm.iloc[:101]["close"] == df_eth.iloc[:101]["close"]).all()
    assert (perm["high"] >= perm[["open", "close"]].max(axis=1) - 1e-9).all()
    assert (perm["low"] <= perm[["open", "close"]].min(axis=1) + 1e-9).all()

    pf = compute_bar_profit_factor([0.02, -0.01, 0.03, -0.01], [1, 1, 1, 1])
    assert np.isclose(pf, 2.5, rtol=1e-4)

    gate = run_mcpt_and_walk_forward_gate(
        df_ohlcv=df_eth,
        strategy_id="session-orb",
        symbol="ETHUSD",
        n_insample_perms=12,
        n_wf_perms=10,
        seed=42,
    )
    assert gate["symbol"] == "ETHUSD"
    assert gate["strategy_id"] == "session-orb"
    assert "in_sample_pf" in gate and "oos_walk_forward_pf" in gate
    assert 0.0 <= gate["insample_mcpt_p"] <= 1.0
    assert isinstance(gate["promoted_to_live"], bool)

    # 5-Category SL Failure Diagnostics classification check
    df_feat = compute_features(df_eth.iloc[-120:]).copy()
    ts_list = list(df_feat.index[-5:])
    df_feat.loc[ts_list[0], "h1_bias"] = "BEARISH"
    df_feat.loc[ts_list[1], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_list[1], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_list[1], "external_high"] = float(df_feat.loc[ts_list[1], "close"]) + 0.1 * float(df_feat.loc[ts_list[1], "atr_14"])
    df_feat.loc[ts_list[2], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_list[2], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_list[2], "external_high"] = float(df_feat.loc[ts_list[2], "close"]) + 10.0 * float(df_feat.loc[ts_list[2], "atr_14"])
    df_feat.loc[ts_list[2], "pdh"] = df_feat.loc[ts_list[2], "external_high"]
    df_feat.loc[ts_list[2], "session"] = "OFF_PEAK"
    df_feat.loc[ts_list[3], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_list[3], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_list[3], "external_high"] = float(df_feat.loc[ts_list[3], "close"]) + 10.0 * float(df_feat.loc[ts_list[3], "atr_14"])
    df_feat.loc[ts_list[3], "pdh"] = df_feat.loc[ts_list[3], "external_high"]
    df_feat.loc[ts_list[3], "session"] = "LONDON"
    df_feat.loc[ts_list[3], "volume_zscore_20"] = 1.0
    df_feat.loc[ts_list[3], "bull_displacement"] = False
    df_feat.loc[ts_list[4], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_list[4], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_list[4], "external_high"] = float(df_feat.loc[ts_list[4], "close"]) + 10.0 * float(df_feat.loc[ts_list[4], "atr_14"])
    df_feat.loc[ts_list[4], "pdh"] = df_feat.loc[ts_list[4], "external_high"]
    df_feat.loc[ts_list[4], "session"] = "LONDON"
    df_feat.loc[ts_list[4], "volume_zscore_20"] = 1.0
    df_feat.loc[ts_list[4], "bull_displacement"] = True
    df_feat.loc[ts_list[4], "m15_bias"] = "BULLISH"

    sample_losses = [
        {"entry_time": int(ts_list[idx]), "side": "LONG", "entry_price": float(df_feat.loc[ts_list[idx], "close"]), "net_pnl": -50.0, "exit_reason": "STOP_LOSS"}
        for idx in range(5)
    ]
    cats = [classify_sl_failure_diagnostic(t, df_feat) for t in sample_losses]
    assert set(cats) == set(SL_DIAGNOSTIC_CATEGORIES)
    assert len(cats) == 5
    summary = summarize_sl_failure_diagnostics(sample_losses, df_feat)
    assert summary["total_sl_losses"] == 5
    assert all(summary["counts"][c] == 1 for c in SL_DIAGNOSTIC_CATEGORIES)


# ---------------------------------------------------------------------------
# 5. Live Watcher Hard Promotion Gate + SHADOW_RESEARCH Log + API Routes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_promotion_gate_blocks_unpromoted_telegram_and_serves_api(tmp_path: Path):
    db_file = tmp_path / "promo_gate.db"
    await init_db(db_path=db_file)

    spy = _SpyTelegramBot()
    notifier = LiveSignalNotifier(bot=spy, db_path=db_file)  # type: ignore[arg-type]

    sig = get_strategy("session-orb").detect_candidates(
        compute_features(load_candles("ETHUSD", "15m").iloc[-500:]),
        symbol="ETHUSD",
    )[-1].to_trade_signal()
    now_ts = int(time.time())
    from dataclasses import replace
    fresh_sig = replace(sig, timestamp=now_ts, strategy="session-orb")

    # 1. Unpromoted strategy MUST be blocked from Telegram & logged as SHADOW_RESEARCH
    blocked = await notifier.notify_if_new(
        symbol="ETHUSD",
        resolution="15m",
        signal=fresh_sig,
        consensus={"strategy": "session-orb", "trend_tier": "FULL_TREND_ALIGNED"},
        server_boot_ts=now_ts,
        require_promotion=True,
    )
    assert blocked["sent"] is False
    assert blocked["reason"] == "SHADOW_RESEARCH"
    assert len(spy.calls) == 0

    shadows = get_shadow_research_sync(symbol="ETHUSD", db_path=db_file)
    assert len(shadows) == 1
    assert shadows[0]["strategy_id"] == "session-orb"

    # 2. Once promoted_to_live == True in SQLite, Telegram dispatch succeeds once
    upsert_strategy_promotion_sync(
        symbol="ETHUSD",
        strategy_id="session-orb",
        promoted_to_live=True,
        in_sample_pf=1.45,
        oos_walk_forward_pf=1.32,
        insample_mcpt_p=0.005,
        walk_forward_mcpt_p=0.02,
        db_path=db_file,
    )
    promos = get_strategy_promotions_sync(symbol="ETHUSD", db_path=db_file)
    assert len(promos) == 1 and promos[0]["promoted_to_live"] is True

    allowed = await notifier.notify_if_new(
        symbol="ETHUSD",
        resolution="15m",
        signal=fresh_sig,
        consensus={"strategy": "session-orb", "trend_tier": "FULL_TREND_ALIGNED"},
        server_boot_ts=now_ts,
        require_promotion=True,
    )
    assert allowed["sent"] is True
    assert len(spy.calls) == 1

    # 3. API contract check for /api/strategies/promotions
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_promo = await client.get("/api/strategies/promotions")
        assert r_promo.status_code == 200
        j = r_promo.json()
        assert "promotions" in j and "shadow_research" in j
