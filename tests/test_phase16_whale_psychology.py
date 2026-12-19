"""
Quant Hydra — Phase 16 Verification Suite (Whale & Crowd Psychology Engine)
===========================================================================
Verifies:
  1. Liquidity Pool ($$$) Detector: Equal Highs/Lows within 0.15*ATR(14), session extremes,
     and asset-scaled psychological round numbers.
  2. Two-Sided Sweep & Inducement Tracker: sweep detection (wick_beyond + close_inside + >=1.6x vol),
     opposing unswept target projection, and SWEPT trap markers.
  3. Whale Absorption Detector: Volume >= 1.8*Vol_MA20 with small body <= 0.30*Range at S/R or round levels.
  4. Leverage Crowd Squeeze Guard: LONG_SQUEEZE_RISK & SHORT_SQUEEZE_RISK on Delta Exchange funding/OI.
  5. Pre-Sweep Trap Filter & Whale-Proof SL Shield (`sweep_wick_extreme ± 0.25*ATR` & round/EQ nudging).
  6. Confluence Radar (`Whale Psychology` weight 2.0 vote) + FastAPI payload integration.
  7. AI Strategy Lab SL Autopsy tags (`SWEPT_AT_ROUND_NUMBER`, `ENTERED_BEFORE_INDUCEMENT_SWEEP`,
     `FUNDING_SQUEEZE_TRAP`) and recommendation synthesis.
  8. Strict causal zero-lookahead integrity across strategies and whale telemetry.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api import main as api_main
from backend import ai_strategy_agents as ai_agents
from backend.ai_strategy_agents import (
    DEFAULT_AGENT_PARAMS,
    SL_AUTOPSY_CAUSES,
    _simulate_and_autopsy,
    _synthesize_recommendations,
)
from backend.confluence_engine import evaluate_confluence
from backend.daily_report import _SL_CAUSE_LABELS
from backend.lookahead_audit import run_lookahead_audit
from backend.whale_psychology import (
    analyze_whale_psychology,
    apply_whale_trap_filter_and_shield,
    compute_causal_whale_arrays,
    compute_whale_shield_stop,
    evaluate_crowd_squeeze_guard,
    is_near_round_number,
    round_numbers_near,
    scaled_round_steps,
)
from core.features import compute_features
from core.strategies.base import TradeSignal


def _make_base_ohlcv(n: int = 80, base_price: float = 2520.0, step_sec: int = 900) -> pd.DataFrame:
    t0 = 1796000000 - (n * step_sec)
    ts = np.arange(t0, t0 + n * step_sec, step_sec, dtype=np.int64)
    rng = np.random.default_rng(16)
    closes = np.full(n, base_price, dtype=float)
    for i in range(1, n):
        closes[i] = closes[i - 1] + rng.normal(0.0, 1.4)
    highs = closes + 4.0
    lows = closes - 4.0
    opens = closes - 0.5
    vols = np.full(n, 1000.0, dtype=float)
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
    return df


def test_scaled_round_numbers_and_eqh_eql_sweep_target():
    assert scaled_round_steps(92000.0, "BTCUSD") == (500.0, 100.0)
    assert scaled_round_steps(2540.0, "ETHUSD") == (50.0, 10.0)
    assert scaled_round_steps(148.0, "SOLUSD") == (5.0, 1.0)
    assert scaled_round_steps(0.62, "XRPUSD") == (0.10, 0.05)

    assert is_near_round_number(2500.8, atr=12.0, symbol="ETHUSD", tol_atr=0.15) == 2500.0
    assert is_near_round_number(2524.0, atr=12.0, symbol="ETHUSD", tol_atr=0.15) is None
    assert 2550.0 in round_numbers_near(2525.0, symbol="ETHUSD", count_each_side=2)

    df = _make_base_ohlcv(n=60, base_price=2525.0)
    # Force flat steady bars so ATR ~ 8.0 and pivot highs/lows are exact
    df["open"] = 2525.0
    df["high"] = 2529.0
    df["low"] = 2521.0
    df["close"] = 2526.0
    df["volume"] = 1000.0

    # Inject two Equal Highs (EQH) around 2552.0 (at bars 20 & 30)
    for b in (20, 30):
        df.iloc[b, df.columns.get_loc("high")] = 2552.0
        df.iloc[b, df.columns.get_loc("close")] = 2536.0
        df.iloc[b, df.columns.get_loc("open")] = 2528.0

    # Inject two Equal Lows (EQL) around 2500.0 (at bars 38 & 48)
    for b in (38, 48):
        df.iloc[b, df.columns.get_loc("low")] = 2500.0
        df.iloc[b, df.columns.get_loc("close")] = 2514.0
        df.iloc[b, df.columns.get_loc("open")] = 2520.0

    # Bar 55 sweeps EQL (low < 2500.0, close > 2500.0) on >= 1.6x Vol_MA20
    df.iloc[55, df.columns.get_loc("low")] = 2491.5
    df.iloc[55, df.columns.get_loc("open")] = 2503.0
    df.iloc[55, df.columns.get_loc("close")] = 2512.0
    df.iloc[55, df.columns.get_loc("high")] = 2514.0
    df.iloc[55, df.columns.get_loc("volume")] = 2400.0

    ctx = compute_causal_whale_arrays(df, symbol="ETHUSD")
    kinds = {ln["kind"] for ln in ctx["liquidity_lines"]}
    assert "EQH" in kinds and "EQL" in kinds
    assert bool(ctx["bull_sweep"][55]) is True
    assert ctx["sweep_wick"][55] == pytest.approx(2491.5)
    assert np.isfinite(ctx["opposing_above"][55]) and ctx["opposing_above"][55] > 2520.0
    assert any(tm["kind"] == "SWEPT" and tm["side"] == "BULLISH" for tm in ctx["trap_markers"])


def test_whale_absorption_and_crowd_squeeze_guard():
    df = _make_base_ohlcv(n=45, base_price=2501.0)
    df["open"] = 2502.0
    df["high"] = 2506.0
    df["low"] = 2498.0
    df["close"] = 2503.0
    df["volume"] = 1000.0

    # Absorption bar at round level 2500: Vol >= 1.8 * Vol_MA20, body <= 0.30 * range, strong lower rejection wick
    i_abs = 42
    df.iloc[i_abs, df.columns.get_loc("high")] = 2506.0
    df.iloc[i_abs, df.columns.get_loc("low")] = 2486.0  # range = 20, lower_wick = 14 > upper_wick = 5
    df.iloc[i_abs, df.columns.get_loc("open")] = 2500.0
    df.iloc[i_abs, df.columns.get_loc("close")] = 2501.0  # body = 1.0 <= 0.30 * 20
    df.iloc[i_abs, df.columns.get_loc("volume")] = 2600.0

    ctx = compute_causal_whale_arrays(df, symbol="ETHUSD")
    assert bool(ctx["absorb_bull"][i_abs]) is True
    assert any(tm["kind"] == "ABSORB" for tm in ctx["trap_markers"])

    # LONG_SQUEEZE_RISK: funding > 0.0003 + rising OI + near resistance
    sq_long = evaluate_crowd_squeeze_guard(
        symbol="ETHUSD",
        close_price=2550.0,
        atr14=12.0,
        open_interest=150000.0,
        prev_open_interest=135000.0,
        funding_rate=0.00065,
        resistance_levels=[2552.0],
        support_levels=[2480.0],
    )
    assert sq_long["flag"] == "LONG_SQUEEZE_RISK"
    assert sq_long["bias_vote"] == -1

    # SHORT_SQUEEZE_RISK: funding < -0.0003 + rising OI + near support
    sq_short = evaluate_crowd_squeeze_guard(
        symbol="ETHUSD",
        close_price=2482.0,
        atr14=12.0,
        open_interest=160000.0,
        prev_open_interest=140000.0,
        funding_rate=-0.00055,
        resistance_levels=[2560.0],
        support_levels=[2480.0],
    )
    assert sq_short["flag"] == "SHORT_SQUEEZE_RISK"
    assert sq_short["bias_vote"] == 1


def test_pre_sweep_trap_filter_and_whale_sl_shield():
    # Shield moves SL beyond sweep_wick_extreme - 0.25*ATR AND outside round/EQ trap zone
    shield = compute_whale_shield_stop(
        entry=2525.0,
        side="LONG",
        atr=10.0,
        base_sl=2500.5,  # sits right at round 2500 trap
        sweep_wick_extreme=2501.0,  # 2501 - 2.5 = 2498.5 -> still within 0.15*10=1.5 of 2500 -> nudge to 2498.0
        equal_levels=[2500.0],
        symbol="ETHUSD",
    )
    assert shield["wick_anchored"] is True
    assert shield["nudged"] is True
    assert shield["stop_loss"] < 2498.5  # nudged safely outside 2500 ± 1.5 trap zone

    # Verify raw breakout directly into unswept EQH gets filtered, while post-sweep entry gets +8 boost
    df = _make_base_ohlcv(n=60, base_price=2525.0)
    df["open"] = 2525.0
    df["high"] = 2529.0
    df["low"] = 2521.0
    df["close"] = 2526.0
    df["volume"] = 1000.0

    # EQH at 2540 (bars 20 & 30)
    for b in (20, 30):
        df.iloc[b, df.columns.get_loc("high")] = 2540.0
        df.iloc[b, df.columns.get_loc("close")] = 2531.0

    # EQL at 2505 (bars 36 & 44) then swept cleanly on bar 54
    for b in (36, 44):
        df.iloc[b, df.columns.get_loc("low")] = 2505.0
        df.iloc[b, df.columns.get_loc("close")] = 2515.0
    df.iloc[54, df.columns.get_loc("low")] = 2496.0
    df.iloc[54, df.columns.get_loc("open")] = 2506.0
    df.iloc[54, df.columns.get_loc("close")] = 2516.0
    df.iloc[54, df.columns.get_loc("volume")] = 2500.0

    # Bar 38 price sits just below unswept EQH (2540) with NO recent sweep
    df.iloc[38, df.columns.get_loc("close")] = 2539.0

    df_feat = compute_features(df)
    ts_trap = int(df_feat.index[38])
    ts_clean = int(df_feat.index[55])

    trap_sig = TradeSignal(
        timestamp=ts_trap,
        datetime=pd.to_datetime(ts_trap, unit="s", utc=True).isoformat(),
        side="LONG",
        entry_price=2539.0,
        stop_loss=2524.0,
        take_profit=2569.0,
        contracts=1,
        risk_reward=2.0,
        session="LONDON",
        reason="Raw Breakout Test",
        strategy="donchian-breakout",
        alpha_score=65,
        human_summary="Breakout into EQH",
    )
    clean_sig = TradeSignal(
        timestamp=ts_clean,
        datetime=pd.to_datetime(ts_clean, unit="s", utc=True).isoformat(),
        side="LONG",
        entry_price=2516.0,
        stop_loss=2500.2,
        take_profit=2548.0,
        contracts=1,
        risk_reward=2.0,
        session="LONDON",
        reason="Post Sweep Long",
        strategy="rp-strategy",
        alpha_score=70,
        human_summary="Post sweep long",
    )

    out = apply_whale_trap_filter_and_shield([trap_sig, clean_sig], df_feat, symbol="ETHUSD")
    timestamps_out = {s.timestamp for s in out}
    assert ts_trap not in timestamps_out
    assert ts_clean in timestamps_out
    shielded = [s for s in out if s.timestamp == ts_clean][0]
    assert shielded.alpha_score >= 78  # +8 post-sweep boost
    assert shielded.stop_loss < 2496.0  # placed below sweep_wick_extreme - 0.25*ATR
    assert shielded.metadata and shielded.metadata["whale_shield"]["wick_anchored"] is True


def test_confluence_radar_and_fastapi_whale_psychology():
    df = _make_base_ohlcv(n=120, base_price=2520.0)
    df_feat = compute_features(df)
    conf = evaluate_confluence(
        "ETHUSD",
        df,
        df_feat=df_feat,
        news_payload={"is_danger_window": False},
        ticker={"funding_rate": 0.0005, "open_interest": 120000.0},
    )
    wh_votes = [v for v in conf["votes"] if v["name"] == "Whale Psychology"]
    assert len(wh_votes) == 1
    assert wh_votes[0]["weight"] == pytest.approx(2.0)
    assert "whale_psychology" in conf
    assert conf["whale_psychology"]["squeeze_guard"]["flag"] in (
        "BALANCED",
        "LONG_SQUEEZE_RISK",
        "SHORT_SQUEEZE_RISK",
    )
    assert conf["bullish_prob"] + conf["bearish_prob"] + conf["neutral_prob"] == pytest.approx(100.0, abs=0.25)
    json.dumps(conf, allow_nan=False)

    wp = analyze_whale_psychology(df_feat, symbol="ETHUSD", funding_rate=0.0005, open_interest=100000.0, prev_open_interest=90000.0)
    assert "squeeze_guard" in wp and "liquidity_lines" in wp and "trap_markers" in wp

    with TestClient(api_main.app) as client:
        r_conf = client.get("/api/confluence/ETHUSD?resolution=15m")
        assert r_conf.status_code == 200
        j_conf = r_conf.json()
        assert "whale_psychology" in j_conf
        assert any(v["name"] == "Whale Psychology" for v in j_conf["votes"])

        r_sig = client.get("/api/signals/ETHUSD?resolution=15m&strategy=rp-strategy")
        assert r_sig.status_code == 200
        assert "whale_psychology" in r_sig.json()


def test_ai_lab_whale_sl_autopsy_causes_and_recommendations(monkeypatch):
    for cause in ("SWEPT_AT_ROUND_NUMBER", "ENTERED_BEFORE_INDUCEMENT_SWEEP", "FUNDING_SQUEEZE_TRAP"):
        assert cause in SL_AUTOPSY_CAUSES
        assert cause in _SL_CAUSE_LABELS

    # Verify _synthesize_recommendations handles each whale SL autopsy tag
    rec_out_all, recs_ui = _synthesize_recommendations(
        dict(DEFAULT_AGENT_PARAMS),
        {
            "sl_causes": {
                **{k: 0 for k in SL_AUTOPSY_CAUSES},
                "SWEPT_AT_ROUND_NUMBER": 2,
                "ENTERED_BEFORE_INDUCEMENT_SWEEP": 2,
                "FUNDING_SQUEEZE_TRAP": 2,
            },
            "regime_breakdown": [],
        },
    )
    fields_rec = {r["field"] for r in recs_ui}
    assert "sl_atr_buffer" in fields_rec
    assert "cooldown_bars" in fields_rec
    assert "htf_alignment_required" in fields_rec
    assert rec_out_all["htf_alignment_required"] is True

    # Construct deterministic OHLCV dataset triggering stopped-out LONGs for all 3 whale SL causes
    df = _make_base_ohlcv(n=100, base_price=2525.0)
    df["open"] = 2525.0
    df["high"] = 2529.0
    df["low"] = 2521.0
    df["close"] = 2526.0
    df["volume"] = 1000.0
    df["funding_rate"] = 0.0
    df["open_interest"] = 100000.0

    # Prior major low at 2508 (bar 20) + internal inducement pivot low at 2514 (bar 34)
    df.iloc[20, df.columns.get_loc("low")] = 2508.0
    df.iloc[34, df.columns.get_loc("low")] = 2514.0

    # Trade 1 at bar 42: crowded funding (> 0.0003) + rising OI -> gentle drift stops out at bar 44 (no news spike bar)
    df.iloc[42, df.columns.get_loc("funding_rate")] = 0.0007
    df.iloc[42, df.columns.get_loc("open_interest")] = 115000.0
    df.iloc[43, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2520.0, 2522.0, 2512.0, 2514.0]
    df.iloc[44, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2514.0, 2516.0, 2505.0, 2508.0]

    # Trade 2 at bar 56: SL parked right at round 2500.0 -> normal-range wick stops out at bar 58
    df.iloc[57, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2518.0, 2520.0, 2507.0, 2509.0]
    df.iloc[58, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2509.0, 2511.0, 2497.0, 2503.0]

    # Trade 3 at bar 72: enters at 2516 ahead of fresh inducement pivot low at 2508 (bar 68, sw_lo=2497)
    df.iloc[68, df.columns.get_loc("low")] = 2508.0
    df.iloc[72, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2518.0, 2520.0, 2514.0, 2516.0]
    df.iloc[73, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2516.0, 2518.0, 2509.0, 2510.0]
    df.iloc[74, [df.columns.get_loc(c) for c in ("open", "high", "low", "close")]] = [2510.0, 2512.0, 2502.5, 2504.0]

    df_feat = compute_features(df)
    ts_idx = df_feat.index.to_numpy(dtype=np.int64)
    synth_sigs = [
        TradeSignal(
            timestamp=int(ts_idx[42]),
            datetime=pd.to_datetime(int(ts_idx[42]), unit="s", utc=True).isoformat(),
            side="LONG",
            entry_price=2525.0,
            stop_loss=2510.0,
            take_profit=2560.0,
            contracts=1,
            risk_reward=2.3,
            session="LONDON",
            reason="Squeeze Test",
            strategy="donchian-breakout",
            alpha_score=70,
            human_summary="Squeeze Test",
        ),
        TradeSignal(
            timestamp=int(ts_idx[56]),
            datetime=pd.to_datetime(int(ts_idx[56]), unit="s", utc=True).isoformat(),
            side="LONG",
            entry_price=2525.0,
            stop_loss=2500.0,
            take_profit=2575.0,
            contracts=1,
            risk_reward=2.0,
            session="LONDON",
            reason="Round SL Test",
            strategy="donchian-breakout",
            alpha_score=70,
            human_summary="Round SL Test",
        ),
        TradeSignal(
            timestamp=int(ts_idx[72]),
            datetime=pd.to_datetime(int(ts_idx[72]), unit="s", utc=True).isoformat(),
            side="LONG",
            entry_price=2516.0,
            stop_loss=2504.0,
            take_profit=2544.0,
            contracts=1,
            risk_reward=2.3,
            session="LONDON",
            reason="Pre-Inducement Test",
            strategy="donchian-breakout",
            alpha_score=70,
            human_summary="Pre-Inducement Test",
        ),
    ]

    monkeypatch.setattr(ai_agents, "_generate_strategy_agent_signals", lambda *a, **kw: synth_sigs)
    n = len(df_feat)
    regimes = np.full(n, "London/NY Liquidity Sweep", dtype=object)
    news_mask = np.zeros(n, dtype=bool)
    sim = _simulate_and_autopsy(
        strategy_id="donchian-breakout",
        symbol="ETHUSD",
        resolution="15m",
        df_feat=df_feat,
        params=dict(DEFAULT_AGENT_PARAMS),
        regimes_arr=regimes,
        news_mask=news_mask,
    )
    assert sim["sl_causes"]["FUNDING_SQUEEZE_TRAP"] >= 1
    assert sim["sl_causes"]["SWEPT_AT_ROUND_NUMBER"] >= 1
    all_tags_flat = {tag for tr in sim["trades"] for tag in tr.get("all_tags", [])}
    assert "ENTERED_BEFORE_INDUCEMENT_SWEEP" in all_tags_flat or sim["sl_causes"]["ENTERED_BEFORE_INDUCEMENT_SWEEP"] >= 1


def test_whale_arrays_and_strategies_strictly_causal_lookahead_audit():
    df = _make_base_ohlcv(n=360, base_price=2520.0)
    # Full lookahead audit across all indicators, features, and strategies
    audit = run_lookahead_audit(df, sample_fractions=(0.65, 0.85))
    assert audit["passed"] is True, f"Lookahead violations: {audit['violations']}"
    assert audit["violations"] == []

    # Direct causal equivalence of compute_causal_whale_arrays on prefix vs full
    ctx_full = compute_causal_whale_arrays(df, symbol="ETHUSD")
    t_sub = 220
    ctx_sub = compute_causal_whale_arrays(df.iloc[:t_sub], symbol="ETHUSD")
    for key in ("eq_high", "eq_low", "inducement_bull", "inducement_bear"):
        np.testing.assert_allclose(ctx_sub[key], ctx_full[key][:t_sub], equal_nan=True)
    for key in ("bull_sweep", "bear_sweep", "absorb_bull", "absorb_bear"):
        np.testing.assert_array_equal(ctx_sub[key], ctx_full[key][:t_sub])
