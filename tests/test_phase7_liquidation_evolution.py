"""
Quant Hydra — tests/test_phase7_liquidation_evolution.py
========================================================
Verification Suite for:
  • Phase 1: CoinGlass v4 / fallback liquidation ingestion + zero-lookahead merge + Deep PA features
  • Phase 2: Dedicated StrategyEvolutionAgent, 6-category SL diagnosis, targeted mutations & cross-regime TP gate
  • Phase 3: NaN/Inf JSON sanitizer & non-blocking async SweepJobManager (`/api/backtest/evolution-sweep` & `/api/backtest/jobs/{job_id}`)
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.evolution_agents import (
    EVOLUTION_STRATEGY_IDS,
    SL_FAILURE_BUCKETS_6,
    StrategyEvolutionAgent,
    build_search_space,
    classify_sl_failure_v2,
    mutate_from_sl_diagnosis,
)
from backtest.job_manager import SweepJobManager
from backtest.pruner import evaluate_cross_regime_tp_consistency
from backtest.quant_math import sanitize_for_json
from core.data_collector import merge_ohlcv_with_liquidations
from core.features import compute_features
from core.storage import get_evolution_runs_sync, init_db, load_candles, save_enriched_candles


# ---------------------------------------------------------------------------
# 1. CoinGlass + Fallback Liquidation & Deep PA Causality (Zero NaN / Inf)
# ---------------------------------------------------------------------------

def test_liquidation_alignment_and_deep_pa_no_nan_no_lookahead(tmp_path: Path):
    df_eth = load_candles("ETHUSD", "15m")
    assert not df_eth.empty and len(df_eth) >= 1000

    # Simulate partial CoinGlass liquidation feed (causal bucket alignment)
    sub_ts = df_eth.index[-200:-100].to_numpy(dtype=np.int64)
    cg_mock = pd.DataFrame(
        {
            "liq_long_usd": np.linspace(50_000.0, 250_000.0, len(sub_ts)),
            "liq_short_usd": np.linspace(30_000.0, 120_000.0, len(sub_ts)),
        },
        index=pd.Index(sub_ts, name="time"),
    )
    merged = merge_ohlcv_with_liquidations(
        df_eth.iloc[:500],
        cg_mock,
        resolution="15m",
        ticker={"open_interest": 1_500_000.0, "funding_rate": 0.01},
    )
    assert len(merged) == 500
    for col in ("liq_long_usd", "liq_short_usd", "nearest_short_liq_price", "nearest_long_liq_price"):
        assert col in merged.columns
        assert merged[col].isna().sum() == 0

    # Strict causality check across all Phase 1 liquidation + PA features
    f_500 = compute_features(df_eth.iloc[:500])
    f_1000 = compute_features(df_eth.iloc[:1000])

    new_cols = [
        "liq_long_usd",
        "liq_short_usd",
        "liq_net_delta",
        "liq_spike_z",
        "nearest_short_liq_price",
        "nearest_long_liq_price",
        "dist_to_short_liq_atr",
        "dist_to_long_liq_atr",
        "post_liq_flush_bull",
        "post_liq_flush_bear",
        "demand_zone_mitigated",
        "supply_zone_mitigated",
        "market_regime",
        "london_sweep_state",
    ]
    for col in new_cols:
        assert col in f_500.columns, f"Missing {col}"
        assert f_500.iloc[60:][col].isna().sum() == 0, f"Unexpected NaNs in {col}"
        va, vb = f_500.iloc[499][col], f_1000.iloc[499][col]
        if isinstance(va, (bool, np.bool_)):
            assert bool(va) == bool(vb)
        elif isinstance(va, (float, np.floating, int, np.integer)):
            assert np.isfinite(float(va))
            assert np.isclose(float(va), float(vb), rtol=1e-12, atol=1e-12), f"Causality fail on {col}"
        else:
            assert va == vb, f"Causality fail on {col}: {va} != {vb}"

    assert set(f_500["market_regime"].unique()).issubset({"TRENDING_BULL", "TRENDING_BEAR", "RANGING_CHOP"})
    assert set(f_500["london_sweep_state"].unique()).issubset(
        {"SWEPT_LOW_ONLY", "SWEPT_HIGH_ONLY", "SWEPT_BOTH", "UNSWEPT"}
    )


# ---------------------------------------------------------------------------
# 2. StrategyEvolutionAgent SL Diagnosis, Targeted Mutation & Cross-Regime Gate
# ---------------------------------------------------------------------------

def test_evolution_agent_sl_diagnosis_mutation_and_cross_regime(tmp_path: Path):
    db_file = tmp_path / "evo.db"
    asyncio.run(init_db(db_path=db_file))

    df_eth = load_candles("ETHUSD", "15m").iloc[-650:]
    df_feat = compute_features(df_eth).copy()

    # Check all surviving positive-expectancy strategy agents are addressable via StrategyEvolutionAgent
    assert len(EVOLUTION_STRATEGY_IDS) == 3
    for sid in EVOLUTION_STRATEGY_IDS:
        ag = StrategyEvolutionAgent(strategy_id=sid, symbol="ETHUSD")
        assert ag.space is not None

    # Check 6 SL failure diagnostic buckets + targeted parameter mutations
    ts_arr = list(df_feat.index[-6:])
    df_feat.loc[ts_arr[0], "market_regime"] = "RANGING_CHOP"
    df_feat.loc[ts_arr[0], "adx_14"] = 14.0
    df_feat.loc[ts_arr[1], "market_regime"] = "TRENDING_BULL"
    df_feat.loc[ts_arr[1], "adx_14"] = 24.0
    df_feat.loc[ts_arr[1], "daily_bias"] = "BEARISH"
    df_feat.loc[ts_arr[2], "market_regime"] = "TRENDING_BULL"
    df_feat.loc[ts_arr[2], "adx_14"] = 24.0
    df_feat.loc[ts_arr[2], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_arr[2], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_arr[2], "dist_to_long_liq_atr"] = 0.6
    df_feat.loc[ts_arr[2], "post_liq_flush_bull"] = False
    df_feat.loc[ts_arr[3], "market_regime"] = "TRENDING_BULL"
    df_feat.loc[ts_arr[3], "adx_14"] = 24.0
    df_feat.loc[ts_arr[3], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_arr[3], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_arr[3], "dist_to_long_liq_atr"] = 2.5
    df_feat.loc[ts_arr[3], "external_high"] = float(df_feat.loc[ts_arr[3], "close"]) + 0.5 * float(df_feat.loc[ts_arr[3], "atr_14"])
    df_feat.loc[ts_arr[4], "market_regime"] = "TRENDING_BULL"
    df_feat.loc[ts_arr[4], "adx_14"] = 24.0
    df_feat.loc[ts_arr[4], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_arr[4], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_arr[4], "dist_to_long_liq_atr"] = 2.5
    df_feat.loc[ts_arr[4], "external_high"] = float(df_feat.loc[ts_arr[4], "close"]) + 5.0 * float(df_feat.loc[ts_arr[4], "atr_14"])
    df_feat.loc[ts_arr[4], "session"] = "OFF_PEAK"
    df_feat.loc[ts_arr[5], "market_regime"] = "TRENDING_BULL"
    df_feat.loc[ts_arr[5], "adx_14"] = 24.0
    df_feat.loc[ts_arr[5], "daily_bias"] = "BULLISH"
    df_feat.loc[ts_arr[5], "h1_bias"] = "BULLISH"
    df_feat.loc[ts_arr[5], "dist_to_long_liq_atr"] = 2.5
    df_feat.loc[ts_arr[5], "external_high"] = float(df_feat.loc[ts_arr[5], "close"]) + 5.0 * float(df_feat.loc[ts_arr[5], "atr_14"])
    df_feat.loc[ts_arr[5], "session"] = "LONDON"
    df_feat.loc[ts_arr[5], "bull_displacement"] = False
    df_feat.loc[ts_arr[5], "bull_fvg"] = False

    strats = ["session_orb"] + ["rp_strategy"] * 5
    cats = [
        classify_sl_failure_v2(
            {"entry_time": int(ts_arr[i]), "side": "LONG", "entry_price": float(df_feat.loc[ts_arr[i], "close"])},
            df_feat,
            strats[i],
        )
        for i in range(6)
    ]
    assert set(cats) == set(SL_FAILURE_BUCKETS_6)

    space = build_search_space("rp_strategy")
    rng = np.random.default_rng(7)
    parent = {
        "min_rr": 2.0,
        "displacement_atr_mult": 1.3,
        "swing_lookback": 15,
        "liq_flush_z_min": 0.5,
        "liq_cluster_buffer_atr": 0.8,
        "adx_min": 16.0,
        "adx_max": 35.0,
        "sl_atr_pad": 1.3,
        "counter_trend_risk_pct": 0.25,
        "session_mask": "ALL",
        "strict_trend_only": False,
    }
    mut_align = mutate_from_sl_diagnosis(parent, "POOR_TIMEFRAME_ALIGNMENT", space, rng)
    assert mut_align["strict_trend_only"] is True and mut_align["min_rr"] >= 2.3
    mut_liq = mutate_from_sl_diagnosis(parent, "ADVERSE_LIQUIDATION_TIMING", space, rng)
    assert mut_liq["liq_flush_z_min"] > parent["liq_flush_z_min"]
    assert mut_liq["liq_cluster_buffer_atr"] > parent["liq_cluster_buffer_atr"]
    mut_sess = mutate_from_sl_diagnosis(parent, "ADVERSE_SESSION_TIMING", space, rng)
    assert mut_sess["session_mask"] == "LONDON_NY"

    # Run evolution agent and confirm persistence in SQLite
    agent = StrategyEvolutionAgent(strategy_id="rp_strategy", symbol="ETHUSD")
    evo_res = agent.run_evolution(
        df_eth,
        df_feat,
        n_iterations=20,
        job_id="test_job_1",
        persist=True,
        n_mcpt_perms=10,
        db_path=db_file,
    )
    assert evo_res["status"] in ("LIVE_PROMOTED", "DROPPED_UNPROFITABLE")
    assert set(evo_res["regime_stats"].keys()) == {"TRENDING_BULL", "TRENDING_BEAR", "RANGING_CHOP"}
    runs = get_evolution_runs_sync(symbol="ETHUSD", db_path=db_file)
    assert len(runs) == 1

    # Cross-regime TP consistency helper check
    cons = evaluate_cross_regime_tp_consistency(
        [
            {"entry_time": int(ts_arr[1]), "net_pnl": 100.0, "exit_reason": "TP_HIT"},
            {"entry_time": int(ts_arr[2]), "net_pnl": 100.0, "exit_reason": "TP_HIT"},
            {"entry_time": int(ts_arr[3]), "net_pnl": -50.0, "exit_reason": "STOP_LOSS"},
        ],
        df_feat,
    )
    assert cons["total_trades"] == 3 and cons["overall_pf"] > 1.0


# ---------------------------------------------------------------------------
# 3. NaN / Inf / Exotic NumPy Generic JSON Sanitizer
# ---------------------------------------------------------------------------

def test_sanitize_for_json_nan_inf_and_np_generic():
    exotic = {
        "a": float("nan"),
        "b": float("inf"),
        "c": float("-inf"),
        "d": np.float32("nan"),
        "e": np.float16("inf"),
        "f": np.int32(9),
        "g": np.bool_(True),
        "h": np.array([1.0, np.nan, np.inf]),
    }
    cleaned = sanitize_for_json(exotic)
    dumped = json.dumps(cleaned, allow_nan=False)
    parsed = json.loads(dumped)
    assert parsed["a"] == 0.0 and parsed["b"] == 0.0 and parsed["c"] == 0.0
    assert parsed["d"] == 0.0 and parsed["e"] == 0.0
    assert parsed["f"] == 9 and parsed["g"] is True
    assert parsed["h"] == [1.0, 0.0, 0.0]


# ---------------------------------------------------------------------------
# 4. Async Evolution Job Lifecycle (Instant Return + Polling + Cancel)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_async_evolution_sweep_job_lifecycle(tmp_path: Path):
    from api.main import app

    jm = SweepJobManager(db_path=tmp_path / "jobs.db")
    t0 = time.monotonic()
    meta = jm.start_evolution_job({
        "symbols": ["ETHUSD"],
        "strategy_ids": ["rp_strategy"],
        "iterations_per_pair": 14,
        "n_mcpt_perms": 10,
        "sync_before_sweep": False,
        "persist": True,
    })
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 200.0
    assert meta["status"] == "RUNNING"
    jid = meta["job_id"]

    # Wait briefly for completion
    final_job = None
    for _ in range(40):
        st = jm.get_job(jid)
        if st and st["status"] in ("COMPLETED", "FAILED"):
            final_job = st
            break
        await asyncio.sleep(0.2)
    assert final_job is not None and final_job["status"] == "COMPLETED"
    assert final_job["result"] is not None

    # API Contract verification (/api/backtest/evolution-sweep -> /api/backtest/jobs/{job_id})
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_post = await client.post(
            "/api/backtest/evolution-sweep",
            json={
                "symbols": ["ETHUSD"],
                "strategy_ids": ["session_orb"],
                "iterations_per_pair": 12,
                "n_mcpt_perms": 10,
                "sync_before_sweep": False,
                "persist": False,
            },
        )
        assert r_post.status_code == 200
        post_json = r_post.json()
        assert "job_id" in post_json and post_json["status"] == "RUNNING"

        r_get = await client.get(f"/api/backtest/jobs/{post_json['job_id']}")
        assert r_get.status_code == 200
        assert r_get.json()["job_id"] == post_json["job_id"]

        r_cancel = await client.post(f"/api/backtest/jobs/{post_json['job_id']}/cancel")
        assert r_cancel.status_code == 200
