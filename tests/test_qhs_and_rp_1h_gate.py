"""
Comprehensive verification for QHS Strategy & Upgraded RP Strategy (15m Both-Side + 1H Close Gate):
  1. QHS Strategy: ATR / Stdev / Linreg non-repainting LuxAlgo TL breaks ('B'/'S'),
     Method 1 (0.5x risk, 1:2 RR) & Method 2 (5-pillar A+ mitigation, 1.0x risk, TP1 60% BE -> TP2 2.5R+),
     and chart overlays (TLs, break markers, FVG/iFVG/Fib zones, TP1/TP2).
  2. QHS Adaptive SQL Self-Tuning (`strategy_paper_trades` M1 vs M2 WR/PF -> FVG floor tightening)
     + Strict causal lookahead audit (`run_lookahead_audit`) for both QHS and RP.
  3. Upgraded RP Strategy: 15m both-side sweeps marking BOTH `RP High` and `RP Low` concurrently,
     strict blocking on intermediate 5m/15m bars before 1H UTC candle close (`awaiting_1h_close`),
     and confirmation on completed 1H candle close with SL strictly beyond the 15m extreme.
  4. FastAPI integration: `/api/signals`, `/api/backtest/run`, `/api/research-lab/overview` (NaN-free JSON).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import api.main as api_main
from backend.lookahead_audit import run_lookahead_audit
from backend.strategies.qhs_strategy import QHSStrategy, get_qhs_adaptive_tuning
from core.features import compute_features
from core.storage import init_db, load_candles
from core.strategies import get_strategy
from core.strategies.rp_strategy import RPStrategy


def _make_double_sweep_then_h1_confirm_df(step_s: int = 900) -> dict:
    """
    Build a deterministic OHLCV dataframe anchored to 2026-11-30 00:00 UTC
    containing a post-14:00 IST (`10:00 UTC` -> `11:00 UTC` hour) double 15m sweep
    (`RP Low` in 10:00-10:15 UTC, then `RP High` in 10:15-10:30 UTC) followed by
    an intermediate bar before hour end (`awaiting_1h_close == True`) and a
    strong 1H bullish body-close completing at `11:00 UTC`.
    """
    start_ts = int(datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc).timestamp())
    n_hours = 40
    bars_per_h = 3600 // step_s
    bars_per_15m = 900 // step_s
    n = n_hours * bars_per_h
    ts = np.arange(start_ts, start_ts + n * step_s, step_s, dtype=np.int64)

    base = 2000.0 + 0.12 * np.arange(n, dtype=float) + 2.8 * np.sin(np.arange(n) / 3.7)
    opens = base.copy()
    closes = base + 0.6
    highs = np.maximum(opens, closes) + 2.4
    lows = np.minimum(opens, closes) - 2.4
    vols = np.full(n, 1000.0)

    # Pick 10:00 UTC (= 15:30 IST) on 2026-12-01 so > 14:00 IST with full warmup
    target_h_open = int(datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc).timestamp())
    h_start_idx = int(np.searchsorted(ts, target_h_open))
    h_end_idx = h_start_idx + bars_per_h - 1  # Closes at 11:00 UTC

    # Sweep 1: 15m RP Low in 10:00-10:15 UTC bucket
    sw_lo_idx = h_start_idx
    prev_lo = float(np.min(lows[max(0, sw_lo_idx - 25 * bars_per_15m) : sw_lo_idx]))
    prev_hi = float(np.max(highs[max(0, sw_lo_idx - 25 * bars_per_15m) : sw_lo_idx]))
    for sub in range(bars_per_15m):
        idx = sw_lo_idx + sub
        opens[idx] = prev_lo + 1.2 + 2.2 * sub
        closes[idx] = prev_lo + 2.5 + 2.5 * sub
        highs[idx] = closes[idx] + 1.2
        lows[idx] = (prev_lo - 4.0) if sub == 0 else (opens[idx] - 2.0)

    # Sweep 2: 15m RP High in 10:15-10:30 UTC bucket
    sw_hi_idx = h_start_idx + bars_per_15m
    for sub in range(bars_per_15m):
        idx = sw_hi_idx + sub
        opens[idx] = prev_hi - 0.8 - 1.8 * sub
        closes[idx] = prev_hi - 1.6 - 2.2 * sub
        highs[idx] = (prev_hi + 4.0) if sub == 0 else (opens[idx] + 1.0)
        lows[idx] = closes[idx] - 1.5

    # Intermediate bars inside 10:30..h_end_idx-1 (both 15m sweeps completed; awaiting 1H close!)
    inter_idx = h_end_idx - 1
    for k_sub, idx in enumerate(range(sw_hi_idx + bars_per_15m, h_end_idx)):
        lift = 1.2 * (k_sub + 1)
        opens[idx] = prev_lo + 4.0 + lift
        closes[idx] = prev_hi + lift
        highs[idx] = closes[idx] + 1.2
        lows[idx] = opens[idx] - 2.5
        vols[idx] = 2200.0 + 40.0 * k_sub

    # 1H completion bar (opens right before 11:00 UTC, closes at 11:00 UTC) with bullish close
    opens[h_end_idx] = closes[inter_idx]
    closes[h_end_idx] = prev_hi + 3.0
    highs[h_end_idx] = closes[h_end_idx] + 0.8
    lows[h_end_idx] = opens[h_end_idx] - 0.8
    vols[h_end_idx] = 2800.0

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(ts, name="timestamp"),
    )
    df_feat = compute_features(df)
    df_feat["h1_bias"] = "BULLISH"
    df_feat["h4_bias"] = "BULLISH"
    df_feat.attrs["resolution"] = "5m" if step_s == 300 else "15m"
    return {
        "df_raw": df,
        "df_feat": df_feat,
        "sw_lo_ts": int(ts[sw_lo_idx]),
        "sw_hi_ts": int(ts[sw_hi_idx]),
        "inter_idx": inter_idx,
        "h_end_idx": h_end_idx,
        "h_end_ts": int(ts[h_end_idx]),
        "expected_rp_low_ext": float(lows[sw_lo_idx]),
    }


def test_qhs_strategy_slope_modes_two_tiers_and_overlays(tmp_path: Path):
    df_eth = load_candles("ETHUSD", "15m")
    if df_eth.empty or len(df_eth) < 400:
        bundle = _make_double_sweep_then_h1_confirm_df(900)
        df_base = bundle["df_raw"]
    else:
        df_base = df_eth.iloc[-600:].copy()
    df_feat = compute_features(df_base)
    df_feat.attrs["symbol"] = "ETHUSD"
    df_feat.attrs["resolution"] = "15m"

    seen_methods = set()
    for mode in ("ATR", "Stdev", "Linreg"):
        strat = get_strategy("qhs-strategy", calc_method=mode, db_path=tmp_path / f"qhs_{mode}.db")
        assert isinstance(strat, QHSStrategy)
        assert strat.calc_method == mode

        sigs = strat.generate_signals(df_feat)
        ov = strat.get_chart_overlays(df_feat, signals=sigs)

        # Zero NaNs/Infs in chart overlays & metadata
        json.dumps(ov, allow_nan=False)
        assert isinstance(ov["lines"], list)
        assert isinstance(ov["zones"], list)
        assert isinstance(ov["markers"], list)
        # Non-repainting LuxAlgo TLs & B/S breakout markers exist on 600 ETH bars
        line_labels = [str(l.get("label", "")) for l in ov["lines"]]
        marker_texts = [str(m.get("text", "")) for m in ov["markers"]]
        assert any("QHS UTL" in lbl or "QHS LTL" in lbl for lbl in line_labels)
        assert any(txt in ("B", "S") for txt in marker_texts)

        for s in sigs:
            meta = s.metadata or {}
            seen_methods.add(meta.get("qhs_method"))
            assert meta.get("qhs_slope_mode") == mode
            if s.side == "LONG":
                assert s.stop_loss < s.entry_price < s.take_profit
            else:
                assert s.take_profit < s.entry_price < s.stop_loss
            if meta.get("qhs_method") == "METHOD_1":
                assert meta.get("risk_multiplier") == 0.5
                assert float(meta.get("tp1_rr", 0.0)) >= 2.0
                assert float(s.risk_reward) >= 1.05
            elif meta.get("qhs_method") == "METHOD_2":
                assert meta.get("risk_multiplier") == 1.0
                assert meta.get("partial_tp1_pct") == 0.60
                assert meta.get("tp2_price") is not None
                assert float(meta.get("tp2_rr", 0.0)) >= 2.0

    assert "METHOD_1" in seen_methods or "METHOD_2" in seen_methods


@pytest.mark.asyncio
async def test_qhs_adaptive_sql_self_tuning_and_lookahead_audit(tmp_path: Path):
    db_file = tmp_path / "qhs_adaptive_test.db"
    await init_db(db_file)

    now_ts = int(time.time())
    with sqlite3.connect(db_file) as conn:
        for idx in range(5):
            conn.execute(
                """
                INSERT INTO strategy_paper_trades (
                    symbol, resolution, strategy_id, strategy_name, side,
                    entry_price, stop_loss, take_profit, atr_at_entry, entry_ts,
                    exit_ts, exit_price, exit_reason, status, outcome,
                    r_multiple, bars_held, conviction, detail, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "ETHUSD",
                    "15m",
                    "qhs_strategy",
                    "QHS Strategy",
                    "LONG",
                    1500.0,
                    1485.0,
                    1530.0,
                    10.0,
                    now_ts - 10_000 + idx * 900,
                    now_ts - 9_100 + idx * 900,
                    1485.0,
                    "SL",
                    "CLOSED",
                    "LOSS",
                    -1.0,
                    2,
                    60,
                    "[M1 Core] Tight stop loss",
                    now_ts,
                    now_ts,
                ),
            )
        conn.execute(
            """
            INSERT INTO strategy_paper_trades (
                symbol, resolution, strategy_id, strategy_name, side,
                entry_price, stop_loss, take_profit, atr_at_entry, entry_ts,
                exit_ts, exit_price, exit_reason, status, outcome,
                r_multiple, bars_held, conviction, detail, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "ETHUSD",
                "15m",
                "qhs_strategy",
                "QHS Strategy",
                "LONG",
                1500.0,
                1485.0,
                1537.5,
                10.0,
                now_ts - 2_000,
                now_ts - 1_100,
                1537.5,
                "TP",
                "CLOSED",
                "WIN",
                2.5,
                4,
                88,
                "[M2 A+] Full 5-pillar mitigation",
                now_ts,
                now_ts,
            ),
        )
        conn.commit()

    tuning = get_qhs_adaptive_tuning("ETHUSD", "15m", db_path=db_file)
    assert tuning["method1"]["trades"] == 5
    assert tuning["method1"]["losses"] == 5
    assert tuning["method1"]["win_rate"] == 0.0
    assert tuning["method2"]["wins"] == 1
    assert tuning["m1_underperforming"] is True
    assert tuning["base_fvg_atr_floor"] >= 0.32

    # Verify zero future leakage for both QHS Strategy and upgraded RP Strategy
    df_eth = load_candles("ETHUSD", "15m")
    if df_eth.empty or len(df_eth) < 250:
        bundle = _make_double_sweep_then_h1_confirm_df(900)
        df_audit = bundle["df_raw"]
    else:
        df_audit = df_eth.iloc[-300:].copy()

    audit = run_lookahead_audit(df_audit, strategy_names=["qhs-strategy", "rp-strategy"])
    assert audit["passed"] is True, f"Lookahead violations: {audit.get('violations')}"


def test_rp_strategy_both_side_15m_sweeps_and_strict_1h_close_gate():
    for step_s in (900, 300):
        bundle = _make_double_sweep_then_h1_confirm_df(step_s=step_s)
        df_feat = bundle["df_feat"]
        rp = RPStrategy()

        # Slice BEFORE 1H candle closes (intermediate bar inside the hour)
        df_pending = df_feat.iloc[: bundle["inter_idx"] + 1]
        sigs_pending = rp.generate_signals(df_pending)
        pending_in_hour = [s for s in sigs_pending if s.timestamp >= bundle["sw_lo_ts"]]
        assert pending_in_hour == [], f"RP triggered prematurely on step_s={step_s} before 1H close"

        ov_pending = rp.get_chart_overlays(df_pending, signals=sigs_pending)
        marker_texts = [str(m.get("text", "")) for m in ov_pending.get("markers", [])]
        # Must mark BOTH RP Low and RP High concurrently on double sweeps!
        assert any("RP Low" in t for t in marker_texts)
        assert any("RP High" in t for t in marker_texts)
        assert ov_pending.get("status", {}).get("awaiting_1h_close") is True

        # Full slice ending at completed 1H candle close bar (bar_close_ts == 11:00 UTC)
        df_confirmed = df_feat.iloc[: bundle["h_end_idx"] + 1]
        sigs_confirmed = rp.generate_signals(df_confirmed)
        at_h1 = [s for s in sigs_confirmed if s.timestamp == bundle["h_end_ts"]]
        assert len(at_h1) == 1, f"Expected confirmed 1H RP entry on step_s={step_s}"
        s0 = at_h1[0]
        assert s0.side == "LONG"
        assert s0.metadata is not None
        assert s0.stop_loss < s0.metadata["rp_low_extreme"] < s0.entry_price
        assert float(s0.risk_reward) >= 1.1


def test_qhs_and_rp_api_backtest_and_research_lab_integration(monkeypatch):
    df_eth = load_candles("ETHUSD", "15m")
    if df_eth.empty or len(df_eth) < 250:
        sample_df = _make_double_sweep_then_h1_confirm_df(900)["df_raw"]
    else:
        sample_df = df_eth.iloc[-250:].copy()
    monkeypatch.setattr(api_main, "load_candles", lambda *_a, **_k: sample_df)
    client = TestClient(api_main.app)

    r_qhs = client.get("/api/signals/ETHUSD?resolution=15m&strategy=qhs-strategy&qhs_slope_mode=Linreg&sync=false")
    assert r_qhs.status_code == 200
    j_qhs = r_qhs.json()
    assert "qhs-strategy" in j_qhs["available_strategies"]
    assert j_qhs["qhs_slope_mode"] == "Linreg"
    assert isinstance(j_qhs.get("qhs_adaptive"), dict)
    json.dumps(j_qhs, allow_nan=False)

    r_rp = client.get("/api/signals/ETHUSD?resolution=15m&strategy=rp-strategy&sync=false")
    assert r_rp.status_code == 200
    j_rp = r_rp.json()
    assert "rp_status" in j_rp
    json.dumps(j_rp, allow_nan=False)

    r_bt = client.post(
        "/api/backtest/run",
        json={
            "symbol": "ETHUSD",
            "resolution": "15m",
            "strategy": "qhs-strategy",
            "qhs_slope_mode": "Stdev",
            "initial_capital": 10000.0,
            "risk_per_trade_pct": 1.0,
            "leverage": 10,
        },
    )
    assert r_bt.status_code == 200
    j_bt = r_bt.json()
    assert j_bt["strategy"] == "qhs-strategy"
    json.dumps(j_bt, allow_nan=False)

    r_over = client.get("/api/research-lab/overview/ETHUSD?resolution=15m&count=220")
    assert r_over.status_code == 200
    j_over = r_over.json()
    assert "qhs_adaptive_tuning" in j_over["strategies"]
    rank_ids = {r["strategy_id"] for r in j_over["strategies"]["rankings"]}
    assert "qhs_strategy" in rank_ids
    spoke_ids = {sp["id"] for sp in j_over["radar"]["modes"]["combined"]["spokes"]}
    assert "qhs_strategy" in spoke_ids
    json.dumps(j_over, allow_nan=False)
