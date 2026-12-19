"""Phase 17 Tests: 3-Rule Valid Order Blocks, 50% P/D Gate, Institutional Anti-Trap & Entry Mode, and neurotrader MCPT."""

from __future__ import annotations

import json
from typing import Any, Dict, List

from fastapi.testclient import TestClient
import numpy as np
import pandas as pd

from api.main import app
from backend.ai_strategy_agents import (
    DEFAULT_AGENT_PARAMS,
    FILTER_GUARDRAIL_KEYS,
    _generate_strategy_agent_signals,
)
from backend.indicators import (
    INDICATOR_CATALOG,
    calc_order_blocks,
    compute_causal_bos_and_order_blocks,
    compute_indicators_payload,
    compute_premium_discount_state,
)
from backend.lookahead_audit import run_lookahead_audit
from backend.mcpt_validator import (
    _classify_mcpt_badge,
    check_parameter_stability_plateau,
    compute_log_return_series,
    compute_position_vector,
    permute_bars,
    run_in_sample_mcpt,
    run_mcpt_validation,
    run_walk_forward_mcpt,
    score_position_log_returns,
)
from backend.strategies.retracement_finder import RetracementFinderStrategy
from backend.whale_psychology import (
    apply_whale_trap_filter_and_shield,
    compute_causal_whale_arrays,
    detect_consolidation_second_move,
    detect_first_mitigation_inducement_traps,
    detect_post_news_fast_sweep_slow_drift,
    evaluate_entry_mode_gate,
)
from core.data_collector import load_candles
from core.features import compute_features
from core.strategies.brad_goh_structure import BradGohStructureStrategy
from core.strategies.base import TradeSignal


def _make_df(n: int = 80, base: float = 100.0, start_ts: int = 1_796_000_000, step_sec: int = 900) -> pd.DataFrame:
    ts = np.arange(start_ts, start_ts + n * step_sec, step_sec, dtype=np.int64)
    o = np.full(n, base, dtype=float)
    h = np.full(n, base + 1.0, dtype=float)
    l = np.full(n, base - 1.0, dtype=float)
    c = np.full(n, base + 0.2, dtype=float)
    v = np.full(n, 500.0, dtype=float)
    df = pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": v}, index=ts)
    df.index.name = "time"
    return df


def test_3rule_order_block_requires_fvg_bos_and_single_touch_expiration():
    # 1. BOS break WITHOUT any 3-candle FVG must NOT create an Order Block
    df_no_fvg = _make_df(n=60, base=100.0)
    # Create swing high at idx 15 = 105.0 (swing_lookback=3)
    df_no_fvg.iloc[15, df_no_fvg.columns.get_loc("high")] = 105.0
    df_no_fvg.iloc[15, df_no_fvg.columns.get_loc("close")] = 104.5
    # Gradual stair-step break at bar 30 with overlapping wicks (no FVG gap!)
    for i in range(26, 32):
        df_no_fvg.iloc[i, df_no_fvg.columns.get_loc("open")] = 100.0 + (i - 26) * 0.9
        df_no_fvg.iloc[i, df_no_fvg.columns.get_loc("close")] = 101.2 + (i - 26) * 0.9
        df_no_fvg.iloc[i, df_no_fvg.columns.get_loc("high")] = 102.0 + (i - 26) * 0.9
        df_no_fvg.iloc[i, df_no_fvg.columns.get_loc("low")] = 99.6 + (i - 26) * 0.8
    df_no_fvg.iloc[27, df_no_fvg.columns.get_loc("open")] = 101.5
    df_no_fvg.iloc[27, df_no_fvg.columns.get_loc("close")] = 100.8  # bearish candle, no FVG after
    res_no_fvg = compute_causal_bos_and_order_blocks(df_no_fvg, swing_lookback=3, impulse_lookback=10)
    assert len(res_no_fvg["bos_events"]) >= 1
    assert len(res_no_fvg["order_blocks"]) == 0

    # 2. BOS break WITH 3-candle FVG marks OB, and first touch mitigates & grey-outs permanently
    df_ob = _make_df(n=70, base=100.0)
    df_ob.iloc[15, df_ob.columns.get_loc("high")] = 105.0
    df_ob.iloc[15, df_ob.columns.get_loc("close")] = 104.0
    # Bearish origin OB candle at bar 27: [99.0 .. 101.0]
    df_ob.iloc[27, df_ob.columns.get_loc("open")] = 100.8
    df_ob.iloc[27, df_ob.columns.get_loc("high")] = 101.0
    df_ob.iloc[27, df_ob.columns.get_loc("low")] = 99.0
    df_ob.iloc[27, df_ob.columns.get_loc("close")] = 99.3
    # Impulse with 3-candle Bullish FVG: bar 28 strong green, bar 29 low > high[27]=101.0
    df_ob.iloc[28, df_ob.columns.get_loc("open")] = 99.4
    df_ob.iloc[28, df_ob.columns.get_loc("high")] = 104.2
    df_ob.iloc[28, df_ob.columns.get_loc("low")] = 99.2
    df_ob.iloc[28, df_ob.columns.get_loc("close")] = 104.0
    df_ob.iloc[29, df_ob.columns.get_loc("open")] = 104.1
    df_ob.iloc[29, df_ob.columns.get_loc("high")] = 107.0
    df_ob.iloc[29, df_ob.columns.get_loc("low")] = 103.2  # > high[27]=101.0 -> Bullish FVG!
    df_ob.iloc[29, df_ob.columns.get_loc("close")] = 106.8  # Closes > swing high 105.0 -> BOS!
    for i in range(30, 45):
        df_ob.iloc[i, df_ob.columns.get_loc("open")] = 106.5
        df_ob.iloc[i, df_ob.columns.get_loc("high")] = 107.5
        df_ob.iloc[i, df_ob.columns.get_loc("low")] = 105.8
        df_ob.iloc[i, df_ob.columns.get_loc("close")] = 106.6

    before_touch = compute_causal_bos_and_order_blocks(df_ob.iloc[:40], swing_lookback=3, impulse_lookback=10)
    assert len(before_touch["order_blocks"]) >= 1
    ob0 = before_touch["order_blocks"][0]
    assert ob0["dir"] == "BULL"
    assert ob0["tier"] == "EXTREME_ORIGIN"
    assert ob0["fvg_confirmed"] is True
    assert ob0["mitigated"] is False
    assert ob0["status"] == "UNMITIGATED"

    # Touch OB at bar 45 (low drops into [99.0 .. 101.0])
    df_ob.iloc[45, df_ob.columns.get_loc("low")] = 100.5
    df_ob.iloc[45, df_ob.columns.get_loc("close")] = 102.0
    for i in range(46, 70):
        df_ob.iloc[i, df_ob.columns.get_loc("open")] = 103.0
        df_ob.iloc[i, df_ob.columns.get_loc("high")] = 104.0
        df_ob.iloc[i, df_ob.columns.get_loc("low")] = 102.5
        df_ob.iloc[i, df_ob.columns.get_loc("close")] = 103.2

    after_touch = compute_causal_bos_and_order_blocks(df_ob, swing_lookback=3, impulse_lookback=10)
    ob_after = after_touch["order_blocks"][0]
    assert ob_after["mitigated"] is True
    assert ob_after["status"] == "MITIGATED"
    assert ob_after["mitigated_idx"] == 45
    assert "148, 163, 184" in ob_after["color"]  # greyed-out mitigated visual style

    # Indicator catalog & payload NaN-free check + causal prefix check
    assert any(item["id"] == "order_blocks" for item in INDICATOR_CATALOG)
    ind_full = calc_order_blocks(df_ob, swing_lookback=3, impulse_lookback=10)
    ind_half = calc_order_blocks(df_ob.iloc[:40], swing_lookback=3, impulse_lookback=10)
    assert ind_full["equilibrium"][:40] == ind_half["equilibrium"][:40]
    payload = compute_indicators_payload(df_ob, indicators=[{"id": "order_blocks", "params": {"swing_lookback": 3}}])
    json.dumps(payload, allow_nan=False)


def test_50pct_premium_discount_gate_across_three_strategies():
    pd_low = compute_premium_discount_state(100.0, 120.0, 106.0)
    assert pd_low["equilibrium"] == 110.0
    assert pd_low["zone"] == "DISCOUNT"
    assert pd_low["allow_long"] is True
    assert pd_low["allow_short"] is False

    pd_high = compute_premium_discount_state(100.0, 120.0, 114.0)
    assert pd_high["zone"] == "PREMIUM"
    assert pd_high["allow_long"] is False
    assert pd_high["allow_short"] is True

    # 1. Brad Goh Structure: no LONG > equilibrium and no SHORT < equilibrium
    df_real = load_candles("ETHUSD", "15m").iloc[-600:]
    df_feat = compute_features(df_real)
    ob_ctx = compute_causal_bos_and_order_blocks(df_feat, swing_lookback=5, impulse_lookback=10)
    eq_map = dict(zip(ob_ctx["times"], ob_ctx["equilibrium"]))

    bg = BradGohStructureStrategy(entry_mode="aggressive")
    bg_sigs = bg.generate_signals(df_feat)
    for sig in bg_sigs:
        eq_val = eq_map.get(int(sig.timestamp))
        if eq_val is not None:
            if sig.side == "LONG":
                assert float(sig.entry_price) <= float(eq_val) + 1e-6
            else:
                assert float(sig.entry_price) >= float(eq_val) - 1e-6

    ov = bg.get_chart_overlays(df_feat)
    assert any(ln["id"] == "bg_pd_equilibrium" for ln in ov["lines"])

    # 2. Liquidity Targeting (`backend/ai_strategy_agents.py`): strict 50% P/D enforcement
    lt_sigs = _generate_strategy_agent_signals("liquidity-targeting", df_feat, DEFAULT_AGENT_PARAMS)
    for sig in lt_sigs:
        eq_val = eq_map.get(int(sig.timestamp))
        if eq_val is not None:
            if sig.side == "LONG":
                assert float(sig.entry_price) <= float(eq_val) + 1e-6
            else:
                assert float(sig.entry_price) >= float(eq_val) - 1e-6

    # 3. Retracement Finder: synthetic Premium close (> equilibrium) blocked while Discount close allowed
    from tests.test_phase12_tp_retracement_exec import _make_synthetic_retracement_df

    df_disc = _make_synthetic_retracement_df(h1_bias="BULLISH", close_below_fib100=False)
    rf_sigs = RetracementFinderStrategy().generate_signals(df_disc)
    assert len(rf_sigs) >= 1
    assert all(float(s.entry_price) <= float((s.metadata or {}).get("bos_equilibrium", s.entry_price)) + 1e-4 for s in rf_sigs)

    df_prem = df_disc.copy()
    # Push confirmation bar 49 close strictly above fib_50 (104.0 -> 104.7)
    df_prem.iloc[48, df_prem.columns.get_loc("open")] = 104.2
    df_prem.iloc[49, df_prem.columns.get_loc("close")] = 104.7
    df_prem.iloc[49, df_prem.columns.get_loc("high")] = 105.0
    rf_prem_sigs = RetracementFinderStrategy().generate_signals(df_prem)
    assert len(rf_prem_sigs) == 0


def test_anti_trap_inducement_consolidation_news_and_entry_mode():
    # 1. First-Mitigation Inducement Filter (EQH/EQL within 0.2*ATR(14))
    df_ind = _make_df(n=70, base=100.0)
    df_ind["high"] = 102.0
    df_ind["low"] = 98.0  # ATR ~ 4.0 -> 0.2 * ATR = 0.80
    # Create two Equal Lows within 0.2*ATR at bars 20 (95.0) and 32 (95.3 -> diff 0.30 <= 0.80)
    for b, lv in ((20, 95.0), (32, 95.3)):
        df_ind.iloc[b, df_ind.columns.get_loc("low")] = lv
        df_ind.iloc[b, df_ind.columns.get_loc("close")] = 99.0
    # Bounce candle right after EQL formed (bar 37, pre-2nd sweep): trapped!
    df_ind.iloc[37, df_ind.columns.get_loc("open")] = 96.5
    df_ind.iloc[37, df_ind.columns.get_loc("close")] = 98.2
    # 2nd sweep at bar 42 runs below EQL (94.0) and reclaims 97.5!
    df_ind.iloc[42, df_ind.columns.get_loc("low")] = 94.0
    df_ind.iloc[42, df_ind.columns.get_loc("open")] = 96.0
    df_ind.iloc[42, df_ind.columns.get_loc("close")] = 97.5

    ind_res = detect_first_mitigation_inducement_traps(df_ind, pivot_order=3, eq_atr_mult=0.20)
    assert any(m["kind"] == "INDUCEMENT_TRAP" for m in ind_res["trap_markers"])
    assert bool(ind_res["inducement_trap_long"][37]) is True
    assert bool(ind_res["second_sweep_long"][42]) is True

    sig_trapped = TradeSignal(
        timestamp=int(df_ind.index[37]),
        datetime="2026-01-01T00:00:00+00:00",
        side="LONG",
        entry_price=98.2,
        stop_loss=95.0,
        take_profit=105.0,
        contracts=1,
        risk_reward=2.1,
        session="LONDON",
        reason="Pre-2nd-sweep trap bounce",
        strategy="rp-strategy",
    )
    sig_post_2nd = TradeSignal(
        timestamp=int(df_ind.index[42]),
        datetime="2026-01-01T01:15:00+00:00",
        side="LONG",
        entry_price=97.5,
        stop_loss=93.8,
        take_profit=105.0,
        contracts=1,
        risk_reward=2.0,
        session="LONDON",
        reason="Post-2nd-sweep valid entry",
        strategy="rp-strategy",
    )
    kept = apply_whale_trap_filter_and_shield([sig_trapped, sig_post_2nd], df_ind, block_pre_sweep_traps=False)
    assert len(kept) == 1
    assert int(kept[0].timestamp) == int(df_ind.index[42])

    # 2. Consolidation "2nd Move" Detector (<1.5*ATR tight box)
    df_box = _make_df(n=45, base=100.0)
    # Earlier high-vol warmup bars so ATR(14) ~ 4.0
    for i in range(18):
        df_box.iloc[i, df_box.columns.get_loc("high")] = 102.5
        df_box.iloc[i, df_box.columns.get_loc("low")] = 97.5
    # Tight 8-bar consolidation [20..27] with range = 101.2 - 99.2 = 2.0 (< 1.5*ATR)
    for i in range(20, 28):
        df_box.iloc[i, df_box.columns.get_loc("open")] = 100.0
        df_box.iloc[i, df_box.columns.get_loc("high")] = 101.2
        df_box.iloc[i, df_box.columns.get_loc("low")] = 99.2
        df_box.iloc[i, df_box.columns.get_loc("close")] = 100.4
    # Bar 28: First breakout ABOVE box_high (101.2) -> FAKEOUT_SWEEP!
    df_box.iloc[28, df_box.columns.get_loc("high")] = 102.4
    df_box.iloc[28, df_box.columns.get_loc("close")] = 101.9
    # Bar 29: Re-enter inside box and Bar 30 breaks opposite boundary < 99.2 -> 2nd Move SHORT!
    df_box.iloc[29, df_box.columns.get_loc("low")] = 99.5
    df_box.iloc[29, df_box.columns.get_loc("close")] = 99.6
    df_box.iloc[30, df_box.columns.get_loc("low")] = 98.0
    df_box.iloc[30, df_box.columns.get_loc("close")] = 98.2

    box_res = detect_consolidation_second_move(df_box, box_window=8, box_atr_mult=1.5)
    assert bool(box_res["fakeout_sweep"][28]) is True
    assert bool(box_res["fakeout_suppress_long"][28]) is True
    assert bool(box_res["second_move_short"][30]) is True
    assert any(m["kind"] == "FAKEOUT_SWEEP" for m in box_res["trap_markers"])

    # 3. Post-News "Fast Sweep, Slow Drift" (suppress 0-15m, detect opposite reversal in 15-45m)
    df_news = _make_df(n=25, base=100.0, start_ts=1_796_000_000, step_sec=300)  # 5m bars
    ev_ts = int(df_news.index[5])
    # Bar 5..8 (0..15m): Fast Sweep UP (100 -> 105)
    df_news.iloc[6, df_news.columns.get_loc("high")] = 105.0
    df_news.iloc[6, df_news.columns.get_loc("close")] = 104.2
    df_news.iloc[7, df_news.columns.get_loc("low")] = 101.5
    df_news.iloc[7, df_news.columns.get_loc("close")] = 102.0
    # Bar 10 (25m post-news, in 15m-45m window): Slow Drift bearish break below post-news low (< 99.0)!
    df_news.iloc[10, df_news.columns.get_loc("open")] = 100.8
    df_news.iloc[10, df_news.columns.get_loc("low")] = 98.1
    df_news.iloc[10, df_news.columns.get_loc("close")] = 98.4

    news_res = detect_post_news_fast_sweep_slow_drift(df_news, news_timestamps=[ev_ts])
    assert bool(news_res["news_suppress"][6]) is True  # 5m post-news suppressed
    assert bool(news_res["news_suppress"][8]) is True  # 15m post-news suppressed
    assert bool(news_res["slow_drift_short"][10]) is True  # 25m reversal detected

    # 4. Dual Entry Mode Toggle + Prefix Causality
    assert evaluate_entry_mode_gate(df_ind, 42, "LONG", entry_mode="aggressive") is True
    assert "entry_mode" in DEFAULT_AGENT_PARAMS
    assert "entry_mode" in FILTER_GUARDRAIL_KEYS

    w_full = compute_causal_whale_arrays(df_ind, symbol="ETHUSD")
    w_half = compute_causal_whale_arrays(df_ind.iloc[:45], symbol="ETHUSD")
    assert np.array_equal(w_full["inducement_trap_long"][:45], w_half["inducement_trap_long"][:45])
    assert np.array_equal(w_full["fakeout_sweep"][:45], w_half["fakeout_sweep"][:45])


def test_neurotrader_mcpt_permute_pos_returns_badges_and_api():
    df = load_candles("ETHUSD", "15m").iloc[-360:]
    # 1. Permutation preserves start & end prices and keeps [0..train_window] untouched for Walk-Forward
    perm_is = permute_bars(df, start_index=0, seed=11)
    assert len(perm_is) == len(df)
    assert np.isclose(perm_is["open"].iloc[0], df["open"].iloc[0], rtol=1e-9, atol=1e-9)
    assert np.isclose(perm_is["close"].iloc[-1], df["close"].iloc[-1], rtol=1e-7, atol=1e-7)
    assert np.all(perm_is["high"] >= perm_is[["open", "close"]].max(axis=1) - 1e-8)
    assert np.all(perm_is["low"] <= perm_is[["open", "close"]].min(axis=1) + 1e-8)

    tw = 220
    perm_wf = permute_bars(df, start_index=tw, seed=22)
    assert np.allclose(perm_wf["close"].iloc[: tw + 1], df["close"].iloc[: tw + 1])
    assert np.isclose(perm_wf["close"].iloc[-1], df["close"].iloc[-1], rtol=1e-7, atol=1e-7)

    # 2. Vectorized [-1, 0, +1] pos[t] * log_ret[t+1] objective scoring
    lret = compute_log_return_series(df)
    assert len(lret) == len(df)
    assert np.all(np.isfinite(lret))
    # Build ideal causal-like test signals matching future signs to test scorer & PASS badge
    assert _classify_mcpt_badge(0.005)["status"] == "PASS"
    assert _classify_mcpt_badge(0.05)["status"] == "OVERFIT_WARNING"
    assert _classify_mcpt_badge(0.025)["status"] == "MARGINAL"

    # Synthetic trend-following signal on clean drift df should achieve low IS/WF p-value cleanly
    n_syn = 400
    idx_syn = np.arange(1_796_000_000, 1_796_000_000 + n_syn * 900, 900, dtype=np.int64)
    # Create autocorrelated 10-bar momentum regimes broken by IID bar permutation
    cycle = np.array([0.8] * 10 + [-0.75] * 10, dtype=float)
    trend = 100.0 + np.cumsum(np.tile(cycle, n_syn // len(cycle)))
    df_syn = pd.DataFrame(
        {
            "open": trend - 0.1,
            "high": trend + 0.6,
            "low": trend - 0.6,
            "close": trend,
            "volume": np.full(n_syn, 1000.0),
        },
        index=idx_syn,
    )

    def _momentum_signal_fn(df_feat: pd.DataFrame, _params: Dict[str, Any]) -> List[Dict[str, Any]]:
        c = df_feat["close"].to_numpy()
        sigs = []
        for i in range(4, len(c) - 1):
            if c[i] > c[i - 1] and c[i - 1] > c[i - 2]:
                sigs.append({"timestamp": int(df_feat.index[i]), "side": "LONG", "stop_loss": c[i] - 5.0, "take_profit": c[i] + 5.0})
            elif c[i] < c[i - 1] and c[i - 1] < c[i - 2]:
                sigs.append({"timestamp": int(df_feat.index[i]), "side": "SHORT", "stop_loss": c[i] + 5.0, "take_profit": c[i] - 5.0})
        return sigs

    pos_syn = compute_position_vector(df_syn, _momentum_signal_fn(df_syn, {}))
    assert set(np.unique(pos_syn)).issubset({-1.0, 0.0, 1.0})
    sc_syn = score_position_log_returns(pos_syn, compute_log_return_series(df_syn))
    assert sc_syn["profit_factor"] > 1.5

    is_mcpt = run_in_sample_mcpt(df_syn, "momentum-probe", n_permutations=200, seed=1, signal_fn=_momentum_signal_fn)
    wf_mcpt = run_walk_forward_mcpt(df_syn, "momentum-probe", train_window=200, n_permutations=100, seed=2, signal_fn=_momentum_signal_fn)
    assert is_mcpt["n_permutations"] == 200
    assert wf_mcpt["n_permutations"] == 100
    assert is_mcpt["p_value"] < 0.01 and is_mcpt["badge"]["status"] == "PASS"
    assert wf_mcpt["p_value"] < 0.01 and wf_mcpt["badge"]["status"] == "PASS"
    assert len(is_mcpt["histogram"]["bins"]) >= 6
    assert any(b["is_real_bucket"] for b in is_mcpt["histogram"]["bins"])

    plateau = check_parameter_stability_plateau(df_syn.iloc[:150], "momentum-probe", signal_fn=_momentum_signal_fn)
    assert plateau["verdict"] == "PLATEAU_STABLE"
    assert len(plateau["grid"]) >= 9

    # Also verify pure-noise random signal triggers OVERFIT_WARNING (p >= 0.05) on stationary random walk
    rng = np.random.default_rng(99)
    rw_ret = rng.normal(0.0, 0.005, size=n_syn)
    rw_close = 100.0 * np.exp(np.cumsum(rw_ret))
    df_rw = pd.DataFrame(
        {"open": rw_close * 0.999, "high": rw_close * 1.003, "low": rw_close * 0.997, "close": rw_close, "volume": np.full(n_syn, 800.0)},
        index=idx_syn,
    )
    is_noise = run_in_sample_mcpt(df_rw, "noise-probe", n_permutations=60, seed=5, signal_fn=_momentum_signal_fn)
    assert is_noise["p_value"] >= 0.05 and is_noise["badge"]["status"] == "OVERFIT_WARNING"

    # 3. Full API integration + lookahead audit (including 'order_blocks' indicator)
    audit = run_lookahead_audit(df, indicator_ids=["ema_20", "rsi", "order_blocks"])
    assert audit["passed"] is True, f"Lookahead violations: {audit['violations']}"

    with TestClient(app) as client:
        sig_res = client.get("/api/signals/ETHUSD?resolution=15m&strategy=brad-goh-market-structure&entry_mode=conservative")
        assert sig_res.status_code == 200
        sig_json = sig_res.json()
        assert sig_json["entry_mode"] == "conservative"
        assert "order_blocks" in sig_json
        assert "anti_trap" in sig_json["whale_psychology"]

        mcpt_res = client.post(
            "/api/ai-lab/mcpt",
            json={
                "strategy_id": "rp-strategy",
                "symbol": "ETHUSD",
                "resolution": "15m",
                "lookback_days": 14,
                "n_insample_perms": 200,
                "n_wf_perms": 100,
            },
        )
        assert mcpt_res.status_code == 200
        mjson = mcpt_res.json()
        assert mjson["in_sample"]["n_permutations"] == 200
        assert mjson["walk_forward"]["n_permutations"] == 100
        assert "stability_plateau" in mjson
        json.dumps(mjson, allow_nan=False)

    # Suppress unused full-validation import check
    assert callable(run_mcpt_validation)
