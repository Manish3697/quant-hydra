"""
Quant Hydra — Phase 13 Verification Suite
=========================================
Tests all 4 Phase 13 pillars + Automated Lookahead Audit:
  1. Automated Zero-Lookahead Bias Audit (`backend/lookahead_audit.py` + GET /api/audit/lookahead/{symbol})
  2. 6 Non-Redundant Indicators (`squeeze_momentum`, `kalman_supertrend`, `wavetrend`,
     `orderflow_sr` >1.3x absorption shelves, `orb_hit_map` <45% target cap,
     `knn_grader` k=15 1-4 grade) + 12-voter Confluence Engine + TimesFM 2.5 Range Cones
  3. EdgeFlo Discipline Suite (`TradeGuardEngine`, SQLite Pre-Session Checklist & rules,
     PaperBroker guardrail lockouts, auto trade_journal, EdgeScore 40/35/25,
     and 3-part Session Review + FastAPI routes)
  4. Harness² Modular Configs, Sequential & Parallel (K=3) compose gate (`>= +0.10` OOS PF
     & `<= 25%` MC p95 DD), Overnight 5-Asset Tournament top-3 promotion, and Dual
     Bull Analyst / Bear Critic gate before unlocking `2.0R` sizing
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.ai_strategy_agents import (
    AI_AGENT_SPECS,
    get_latest_tournament,
    list_ai_agents,
    run_harness2_optimization,
    run_overnight_tournament,
    save_agent_harness_config,
)
from backend.confluence_engine import evaluate_confluence
from backend.indicators import (
    INDICATOR_CATALOG,
    calc_kalman_supertrend,
    calc_knn_grader,
    calc_orb_hit_map,
    calc_orderflow_sr,
    calc_squeeze_momentum,
    calc_wavetrend,
    compute_indicators_payload,
    evaluate_orb_target_cap,
)
from backend.lookahead_audit import run_lookahead_audit
from backend.timesfm_cone import cap_tp_by_timesfm_p90, forecast_range_cone
from backend.tradeguard import (
    TradeGuardEngine,
    compute_edge_score,
    generate_session_review,
)
from core.features import compute_features
from core.quant_models.consensus import evaluate_multi_model_consensus
from execution.paper_broker import PaperBroker
from risk.gatekeeper import compute_adaptive_risk_profile

_IST = timezone(timedelta(hours=5, minutes=30))


def _make_ohlcv_df(n: int = 360, step_secs: int = 900, base_price: float = 2400.0) -> pd.DataFrame:
    # Start on a clean IST midnight boundary so ORB 13:30 / 19:00 IST windows appear multiple times
    start_dt = datetime(2026, 2, 1, 0, 0, tzinfo=_IST)
    start_ts = int(start_dt.timestamp())
    ts = np.arange(start_ts, start_ts + n * step_secs, step_secs, dtype=np.int64)
    t_lin = np.linspace(0.0, 12.0 * np.pi, n)
    trend = np.linspace(0.0, 95.0, n)
    wave = 26.0 * np.sin(t_lin) + 11.0 * np.cos(0.45 * t_lin)
    close = base_price + trend + wave
    open_ = np.concatenate(([close[0] - 2.0], close[:-1]))
    spread = 4.5 + np.abs(np.cos(t_lin)) * 3.5
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    vol = 900.0 + 450.0 * (np.sin(t_lin * 1.3) ** 2)
    df = pd.DataFrame(
        {
            "timestamp": ts,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
        },
        index=pd.Index(ts, name="timestamp"),
    )
    df.attrs["resolution"] = "15m"
    return df


# ---------------------------------------------------------------------------
# 1. Automated Zero-Lookahead Bias Audit
# ---------------------------------------------------------------------------

def test_automated_lookahead_audit_passes():
    df = _make_ohlcv_df(n=360)
    audit = run_lookahead_audit(df, sample_fractions=(0.65, 0.85))
    assert audit["bars_total"] == 360
    assert audit["violations"] == [], f"Unexpected lookahead violations: {audit['violations']}"
    assert audit["passed"] is True
    assert len(audit["indicator_checks"]) > 0
    assert len(audit["feature_checks"]) > 0
    assert len(audit["strategy_checks"]) > 0
    json.dumps(audit, allow_nan=False)


# ---------------------------------------------------------------------------
# 2. 6 Non-Redundant Indicators, Confluence 12-Voter & TimesFM Range Cones
# ---------------------------------------------------------------------------

def test_six_non_redundant_indicators_and_timesfm_cone():
    df = _make_ohlcv_df(n=360)
    expected_ids = {
        "squeeze_momentum",
        "kalman_supertrend",
        "wavetrend",
        "orderflow_sr",
        "orb_hit_map",
        "knn_grader",
    }
    catalog_ids = {item["id"] for item in INDICATOR_CATALOG}
    assert expected_ids.issubset(catalog_ids)

    sqz = calc_squeeze_momentum(df)
    assert len(sqz["histogram"]) == len(df)
    assert "sqz_on" in sqz["latest"]

    kst = calc_kalman_supertrend(df)
    assert len(kst["line"]) == len(df)
    assert len(kst["kalman"]) == len(df)

    wt = calc_wavetrend(df)
    assert len(wt["wt1"]) == len(df)
    assert len(wt["wt2"]) == len(df)

    # OrderFlow S/R with strong buying dominance at last bars to trigger >=1.3x absorption shelf
    df_abs = df.copy()
    hi_anchor = float(df_abs["high"].iloc[-5:].max())
    lo_anchor = hi_anchor - 2.0
    for idx in range(-5, 0):
        df_abs.iloc[idx, df_abs.columns.get_loc("low")] = lo_anchor
        df_abs.iloc[idx, df_abs.columns.get_loc("high")] = hi_anchor
        df_abs.iloc[idx, df_abs.columns.get_loc("close")] = hi_anchor - 0.05
        df_abs.iloc[idx, df_abs.columns.get_loc("volume")] = 8000.0
    of_sr = calc_orderflow_sr(df_abs, bins=28, lookback=120, absorption_mult=1.3)
    assert len(of_sr["shelves"]) >= 1
    assert any(bool(s["absorption"]) and s["delta_ratio"] >= 1.3 for s in of_sr["shelves"])

    # kNN Grader (k=15 cosine similarity)
    knn = calc_knn_grader(df, k=15, forward_bars=8)
    assert knn["k"] == 15
    assert knn["latest"]["grade"] in (1, 2, 3, 4)
    assert 0.0 <= knn["latest"]["win_pct"] <= 100.0

    # ORB Hit-Rate Map & auto-capping < 45% targets
    orb_map = calc_orb_hit_map(df)
    assert set(orb_map["targets"].keys()) == {"VWAP", "PDH", "PDL"}
    synthetic_poor_map = {
        "min_hit_rate_pct": 45.0,
        "capped_targets": ["PDH"],
        "targets": {
            "VWAP": {"price": 2495.0, "hit_rate_pct": 62.0, "samples": 8, "capped": False},
            "PDH": {"price": 2520.0, "hit_rate_pct": 31.0, "samples": 9, "capped": True},
            "PDL": {"price": 2440.0, "hit_rate_pct": 58.0, "samples": 7, "capped": False},
        },
    }
    capped_tp, was_capped, cap_info = evaluate_orb_target_cap(
        df, entry=2500.0, side="LONG", tp_price=2565.0, sl_price=2485.0, orb_map=synthetic_poor_map
    )
    assert was_capped is True
    assert capped_tp <= 2520.0
    assert "PDH" in cap_info["capped_targets"]

    # TimesFM 2.5 range cone (with ATR fallback) & P90 bounding
    cone = forecast_range_cone(df, resolution="15m", horizon=12, use_timesfm=True)
    assert cone["horizon"] == 12
    assert len(cone["bands"]) == 12
    for b in cone["bands"]:
        assert b["p10"] <= b["p25"] <= b["p50"] <= b["p75"] <= b["p90"]
    upper_p90 = float(cone["upper_envelope"])
    bounded_tp, is_cone_capped, _ = cap_tp_by_timesfm_p90(
        entry=float(df["close"].iloc[-1]),
        side="LONG",
        tp_price=upper_p90 + 180.0,
        sl_price=float(df["close"].iloc[-1]) - 12.0,
        cone=cone,
    )
    assert is_cone_capped is True
    assert bounded_tp <= upper_p90 + 1e-4

    # Confluence Engine (14 votes incl. QHS & Whale Psychology) + Full Indicators Payload JSON NaN safety
    conf = evaluate_confluence("ETHUSD", df, news_payload={"is_danger_window": False})
    assert conf["total_votes"] == 14
    assert conf["bullish_prob"] + conf["bearish_prob"] + conf["neutral_prob"] == pytest.approx(100.0, abs=0.25)
    assert "knn_grader" in conf and "timesfm_cone" in conf and "orb_hit_map" in conf
    payload = compute_indicators_payload(
        df,
        [{"id": iid, "params": {}} for iid in expected_ids],
    )
    assert set(payload["indicators"].keys()) == expected_ids
    json.dumps(conf, allow_nan=False)
    json.dumps(payload, allow_nan=False)


# ---------------------------------------------------------------------------
# 3. EdgeFlo Discipline Suite: TradeGuard, PaperBroker, EdgeScore & Review
# ---------------------------------------------------------------------------

def test_tradeguard_checklist_rules_journal_edgescore_and_session_review(tmp_path: Path):
    db_file = tmp_path / "tradeguard_unit.db"
    tg = TradeGuardEngine(db_path=db_file)
    safe_news = {"is_danger_window": False, "active_danger_event": None}
    now_s = int(time.time())

    # Incomplete checklist locks by default
    st0 = tg.evaluate_guardrails(symbol="ETHUSD", news_payload=safe_news, now_ts=now_s)
    assert st0["allowed"] is False
    assert any("PRE_SESSION_CHECKLIST" in r for r in st0["active_lock_reasons"])

    # Completing all 4 items unlocks execution
    tg.save_checklist(
        {
            "htf_bias_confirmed": True,
            "strategy_locked": True,
            "max_daily_risk_set": True,
            "red_news_checked": True,
            "locked_strategy": "rp-strategy",
            "htf_bias_note": "BULLISH",
        }
    )
    st1 = tg.evaluate_guardrails(symbol="ETHUSD", side="LONG", htf_bias="BULLISH", news_payload=safe_news, now_ts=now_s)
    assert st1["allowed"] is True

    # HTF misalignment locks opposing side
    st_htf = tg.evaluate_guardrails(symbol="ETHUSD", side="SHORT", htf_bias="BULLISH", news_payload=safe_news, now_ts=now_s)
    assert st_htf["allowed"] is False
    assert any("HTF_MISALIGNED" in r for r in st_htf["active_lock_reasons"])

    # Red-folder news danger window locks execution
    st_news = tg.evaluate_guardrails(
        symbol="ETHUSD",
        news_payload={"is_danger_window": True, "active_danger_event": {"title": "US CPI", "minutes_until": 4.0}},
        now_ts=now_s,
    )
    assert st_news["allowed"] is False
    assert any("NEWS_LOCKOUT" in r for r in st_news["active_lock_reasons"])

    # 2 consecutive SLs trigger 30m cooldown + -2.0R daily max loss lockout
    tg.log_trade_journal(
        symbol="ETHUSD",
        strategy="rp-strategy",
        side="LONG",
        session="LONDON",
        entry_price=2400.0,
        exit_price=2380.0,
        rr_planned=2.0,
        realized_r=-1.0,
        net_pnl=-100.0,
        mfe_r=0.4,
        mae_r=1.0,
        rule_compliant=True,
        emotion_tag="CALM",
        exit_reason="SL_HIT",
        opened_at=now_s - 900,
        closed_at=now_s - 600,
    )
    tg.log_trade_journal(
        symbol="ETHUSD",
        strategy="rp-strategy",
        side="LONG",
        session="NY",
        entry_price=2410.0,
        exit_price=2390.0,
        rr_planned=2.0,
        realized_r=-1.0,
        net_pnl=-100.0,
        mfe_r=0.2,
        mae_r=1.0,
        rule_compliant=False,
        emotion_tag="FOMO",
        exit_reason="SL_HIT",
        opened_at=now_s - 300,
        closed_at=now_s - 120,
    )
    st_loss = tg.evaluate_guardrails(symbol="ETHUSD", news_payload=safe_news, now_ts=now_s)
    assert st_loss["allowed"] is False
    assert st_loss["stats_today"]["consec_sl"] == 2
    assert st_loss["stats_today"]["cooldown_remaining_sec"] > 0
    assert any("DAILY_LOSS_LIMIT" in r for r in st_loss["active_lock_reasons"])
    assert any("LOSS_STREAK_COOLDOWN" in r for r in st_loss["active_lock_reasons"])

    # Raise daily R limit & add 2 winning trades -> verify max_trades_per_day = 4, EdgeScore, and Session Review
    tg.update_rules({"max_daily_loss_r": 10.0, "loss_streak_cooldown_mins": 0})
    tg.log_trade_journal(
        symbol="ETHUSD",
        strategy="retracement_finder",
        side="LONG",
        session="LONDON",
        entry_price=2395.0,
        exit_price=2445.0,
        rr_planned=2.5,
        realized_r=2.5,
        net_pnl=250.0,
        mfe_r=2.6,
        mae_r=0.2,
        rule_compliant=True,
        emotion_tag="CALM",
        exit_reason="TP_HIT",
        opened_at=now_s - 60,
        closed_at=now_s - 30,
    )
    tg.log_trade_journal(
        symbol="ETHUSD",
        strategy="retracement_finder",
        side="LONG",
        session="LONDON",
        entry_price=2440.0,
        exit_price=2480.0,
        rr_planned=2.0,
        realized_r=2.0,
        net_pnl=200.0,
        mfe_r=2.1,
        mae_r=0.1,
        rule_compliant=True,
        emotion_tag="CALM",
        exit_reason="TP_HIT",
        opened_at=now_s - 25,
        closed_at=now_s - 5,
    )
    st_max = tg.evaluate_guardrails(symbol="ETHUSD", news_payload=safe_news, now_ts=now_s)
    assert st_max["allowed"] is False
    assert any("MAX_TRADES_DAY" in r for r in st_max["active_lock_reasons"])

    entries = tg.list_journal(limit=20)
    assert len(entries) == 4
    edge = compute_edge_score(entries)
    assert edge["total_trades"] == 4
    assert edge["rule_compliant_pct"] == pytest.approx(75.0, abs=0.1)
    assert 0.0 <= edge["edge_score"] <= 100.0

    review = generate_session_review(entries)
    assert review["sample_size"] == 4
    assert len(review["winning_pattern"]) > 5
    assert len(review["costly_mistake"]) > 5
    assert len(review["rule_for_next_session"]) > 5


@pytest.mark.asyncio
async def test_paper_broker_enforces_tradeguard_and_auto_journals(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("backend.tradeguard.get_red_folder_calendar", lambda **kw: {"is_danger_window": False})
    broker = PaperBroker(db_path=tmp_path / "paper_tg.db", initial_capital=10000.0)
    broker.last_mark_prices["ETHUSD"] = 2400.0

    # Checklist incomplete -> enforce_tradeguard=True blocks manual order
    with pytest.raises(ValueError, match="TradeGuard"):
        await broker.place_manual_order(
            symbol="ETHUSD",
            side="LONG",
            lots=2,
            leverage=10,
            stop_loss=2370.0,
            take_profit=2460.0,
            enforce_tradeguard=True,
        )

    # Complete checklist -> order succeeds and close auto-logs to trade_journal
    broker.tradeguard.save_checklist(
        {
            "htf_bias_confirmed": True,
            "strategy_locked": True,
            "max_daily_risk_set": True,
            "red_news_checked": True,
            "locked_strategy": "rp-strategy",
            "htf_bias_note": "BULLISH",
        }
    )
    order = await broker.place_manual_order(
        symbol="ETHUSD",
        side="LONG",
        lots=2,
        leverage=10,
        stop_loss=2370.0,
        take_profit=2460.0,
        htf_bias="BULLISH",
        enforce_tradeguard=True,
    )
    assert order["status"] == "OPEN"
    closed = await broker.close_position(order["position_id"], exit_price=2450.0, exit_reason="TP_HIT")
    assert closed is not None
    status = broker.get_status()
    assert len(status["trade_journal"]) == 1
    assert status["trade_journal"][0]["paper_trade_id"] == order["position_id"]
    assert status["edge_score"]["total_trades"] == 1


# ---------------------------------------------------------------------------
# 4. Harness², Overnight Tournament & Dual Critic 2.0R Gate
# ---------------------------------------------------------------------------

def test_harness2_tournament_and_dual_critic_2r_gate(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "harness2_test.db"
    monkeypatch.setattr("core.storage._SQLITE_DB", db_file)

    assert any(s["strategy_id"] == "retracement_finder" for s in AI_AGENT_SPECS)

    # Save custom rules_config / filter_guardrails / sl_tp_policy
    saved = save_agent_harness_config(
        strategy_id="retracement_finder",
        symbol="ETHUSD",
        rules_config={"adx_min": 21.0, "cooldown_bars": 5},
        filter_guardrails={"max_extension_atr": 1.6, "htf_alignment_required": True},
        sl_tp_policy={"sl_atr_buffer": 0.25, "atr_sl_mult": 1.4},
    )
    assert saved["rules_config"]["adx_min"] == 21.0
    assert saved["filter_guardrails"]["max_extension_atr"] == 1.6
    assert saved["sl_tp_policy"]["atr_sl_mult"] == 1.4

    agents = list_ai_agents("ETHUSD")
    rf = next(a for a in agents if a["strategy_id"] == "retracement_finder")
    assert rf["rules_config"]["adx_min"] == 21.0

    # Sequential & Parallel K=3 Harness² optimization + strict compose gate
    h_seq = run_harness2_optimization(
        strategy_id="rp-strategy",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=60,
        mode="sequential",
        k_branches=1,
    )
    assert h_seq["mode"] == "sequential"
    assert len(h_seq["candidates"]) == 1

    h_par = run_harness2_optimization(
        strategy_id="rp-strategy",
        symbol="ETHUSD",
        resolution="15m",
        lookback_days=60,
        mode="parallel",
        k_branches=3,
        min_pf_gain=0.10,
        max_mc_dd_pct=25.0,
    )
    assert h_par["mode"] == "parallel"
    assert len(h_par["candidates"]) == 3
    if h_par["composed"]:
        assert h_par["winner"]["delta_pf"] >= 0.10
        assert h_par["winner"]["mc_p95_max_dd_pct"] <= 25.0
    else:
        assert h_par["rejection_reason"] is not None

    # Overnight 5-asset tournament -> promotes Top 3 cleanly
    tourn = run_overnight_tournament(
        symbols=("ETHUSD", "BTCUSD", "XAUUSD", "SOLUSD", "ZECUSD"),
        resolution="15m",
        lookback_days=30,
        top_k_promote=3,
    )
    assert tourn["total_entries"] >= 5
    assert len(tourn["promoted_top3"]) == 3
    assert all(row["promoted"] is True for row in tourn["promoted_top3"])
    cached_t = get_latest_tournament()
    assert cached_t is not None and len(cached_t["promoted_top3"]) == 3

    # Dual Bull Analyst + Bear Critic gate required before 2.0R sizing
    blocked_2r = compute_adaptive_risk_profile(
        symbol="ETHUSD",
        side="LONG",
        base_risk_pct=1.0,
        confluence_pct=88.0,
        h4_bias="BULLISH",
        h1_bias="BULLISH",
        volume_ratio=1.5,
        is_danger_window=False,
        bull_analyst_approved=True,
        bear_critic_approved=False,
    )
    assert blocked_2r["risk_r_multiplier"] == pytest.approx(1.0)
    assert blocked_2r["dual_critics_approved"] is False

    unlocked_2r = compute_adaptive_risk_profile(
        symbol="ETHUSD",
        side="LONG",
        base_risk_pct=1.0,
        confluence_pct=88.0,
        h4_bias="BULLISH",
        h1_bias="BULLISH",
        volume_ratio=1.5,
        is_danger_window=False,
        bull_analyst_approved=True,
        bear_critic_approved=True,
    )
    assert unlocked_2r["risk_r_multiplier"] == pytest.approx(2.0)
    assert unlocked_2r["dual_critics_approved"] is True

    df = _make_ohlcv_df(n=200)
    df_feat = compute_features(df)
    consensus = evaluate_multi_model_consensus(
        symbol="ETHUSD",
        resolution="15m",
        strategy="rp-strategy",
        df_ohlcv=df,
        df_feat=df_feat,
    )
    assert "bull_analyst_approved" in consensus
    assert "bear_critic_approved" in consensus
    assert "two_r_unlocked" in consensus
    assert "two_r_gate_reason" in consensus


# ---------------------------------------------------------------------------
# 5. FastAPI Endpoints Integration (Lookahead, Cone, TradeGuard, Journal, Lab)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_phase13_fastapi_routes(tmp_path: Path, monkeypatch):
    from api import main as api_main
    from backend.tradeguard import TradeGuardEngine

    db_file = tmp_path / "api_phase13.db"
    monkeypatch.setattr("core.storage._SQLITE_DB", db_file)
    broker = PaperBroker(db_path=db_file, initial_capital=10000.0)
    broker.tradeguard = TradeGuardEngine(db_path=db_file)
    monkeypatch.setattr(api_main, "_paper_broker", broker)
    monkeypatch.setattr("backend.tradeguard.get_red_folder_calendar", lambda **kw: {"is_danger_window": False})

    transport = httpx.ASGITransport(app=api_main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_audit = await client.get("/api/audit/lookahead/ETHUSD?resolution=15m&bars=180")
        assert r_audit.status_code == 200
        assert r_audit.json()["passed"] is True

        r_cone = await client.get("/api/forecast/cone/ETHUSD?resolution=15m&horizon=12")
        assert r_cone.status_code == 200
        assert len(r_cone.json()["bands"]) == 12

        r_tg = await client.get("/api/tradeguard/status?symbol=ETHUSD")
        assert r_tg.status_code == 200
        assert r_tg.json()["allowed"] is False

        r_chk = await client.post(
            "/api/tradeguard/checklist",
            json={
                "htf_bias_confirmed": True,
                "strategy_locked": True,
                "max_daily_risk_set": True,
                "red_news_checked": True,
                "locked_strategy": "rp-strategy",
                "htf_bias_note": "NEUTRAL",
            },
        )
        assert r_chk.status_code == 200
        assert r_chk.json()["tradeguard"]["allowed"] is True

        r_rules = await client.put("/api/tradeguard/rules", json={"max_trades_per_day": 5})
        assert r_rules.status_code == 200
        assert r_rules.json()["rules"]["max_trades_per_day"] == 5

        r_rev = await client.post("/api/journal/session-review")
        assert r_rev.status_code == 200
        assert "winning_pattern" in r_rev.json()

        r_cfg = await client.put(
            "/api/ai-lab/agents/rp-strategy/config",
            json={"symbol": "ETHUSD", "rules_config": {"adx_min": 19.5}, "sl_tp_policy": {"atr_sl_mult": 1.3}},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["rules_config"]["adx_min"] == 19.5
        assert r_cfg.json()["sl_tp_policy"]["atr_sl_mult"] == 1.3

        r_h2 = await client.post(
            "/api/ai-lab/harness2",
            json={"strategy_id": "rp-strategy", "symbol": "ETHUSD", "resolution": "15m", "lookback_days": 60, "mode": "parallel", "k_branches": 3},
        )
        assert r_h2.status_code == 200
        assert r_h2.json()["k_branches"] == 3

        r_tour = await client.get("/api/ai-lab/tournament/latest")
        assert r_tour.status_code == 200
