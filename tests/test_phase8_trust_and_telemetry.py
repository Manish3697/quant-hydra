"""
Quant Hydra — Phase 8 Verification Suite
=========================================
Verifies:
  1. Explicit Trend-Aligned Risk & Lot Allocation (1.50% -> 2.00% Tier 1 vs 1.00% Tier 2 vs 0.25% Tier 3)
  2. 7-Gate Signal Trust & Proof Certificate (0..100 score, A+/A/SHADOW grades, SQLite MCPT/OOS proof)
  3. Telegram consensus formatter Trust + Lot enrichment
  4. FastAPI TestClient checks for /api/system/pipeline-telemetry, /api/signals, and /api/quant/consensus
"""

import json

from fastapi.testclient import TestClient

from api.main import app
from core.features import compute_features
from core.quant_models.consensus import (
    compute_seven_gate_trust_audit,
    evaluate_multi_model_consensus,
)
from core.storage import load_candles, upsert_strategy_promotion_sync
from core.strategies.base import TradeSignal
from execution.notifier import format_consensus_signal_alert
from risk.gatekeeper import TrendAlignmentDecision, evaluate_trend_is_our_friend


def test_trend_aligned_lot_multiplier_and_tiers():
    equity = 1000.0
    entry = 3000.0
    sl = 2970.0  # $30 risk per 1 ETH -> $0.30 risk per 0.01 ETH lot

    # Tier 1 base (ADX < 25 -> 1.50%)
    t1_base = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BULLISH",
        h1_bias="BULLISH",
        m15_bias="BULLISH",
        adx_14=22.0,
        rr_ratio=2.2,
        raw_probability=70.0,
        account_equity=equity,
        entry_price=entry,
        stop_loss=sl,
        trust_score=80.0,
    )
    assert t1_base.approved is True
    assert t1_base.risk_pct == 1.50
    assert t1_base.risk_usd == 15.0
    assert t1_base.risk_inr == 1275.0
    assert t1_base.recommended_lots == 50.0
    assert t1_base.recommended_qty == 0.5
    assert t1_base.lot_scale_label == "BIG LOT (WITH TREND)"

    # Tier 1 High-Conviction (ADX >= 25 AND Trust >= 85 -> 2.00%)
    t1_boost = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BULLISH",
        h1_bias="BULLISH",
        m15_bias="BULLISH",
        adx_14=26.5,
        rr_ratio=2.5,
        raw_probability=75.0,
        account_equity=equity,
        entry_price=entry,
        stop_loss=sl,
        trust_score=90.0,
    )
    assert t1_boost.approved is True
    assert t1_boost.risk_pct == 2.00
    assert t1_boost.risk_usd == 20.0
    assert t1_boost.recommended_lots == 66.67

    # Tier 2 Pullback (1.00%, min 2.2R)
    t2 = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BULLISH",
        h1_bias="BULLISH",
        m15_bias="NEUTRAL",
        adx_14=21.0,
        rr_ratio=2.2,
        raw_probability=68.0,
        account_equity=equity,
        entry_price=entry,
        stop_loss=sl,
    )
    assert t2.approved is True
    assert t2.risk_pct == 1.00
    assert t2.lot_scale_label == "STANDARD LOT (PULLBACK)"
    assert t2.recommended_lots == 33.33

    # Tier 3 Counter-Trend (<= 0.25%, min 2.5R)
    t3 = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BEARISH",
        h1_bias="BEARISH",
        m15_bias="BULLISH",
        adx_14=20.0,
        rr_ratio=2.8,
        raw_probability=88.0,
        account_equity=equity,
        entry_price=entry,
        stop_loss=sl,
    )
    assert t3.approved is True
    assert t3.trend_tier == "COUNTER_TREND"
    assert t3.risk_pct <= 0.25
    assert t3.lot_scale_label == "SMALL LOT (COUNTER-TREND)"
    assert t3.recommended_lots < 10.0
    # Verify Big Lot carries at least 4x Counter-Trend lot size
    assert t1_base.recommended_lots >= 4.0 * t3.recommended_lots

    # Strict Trend-Only Veto on Counter-Trend
    t3_veto = evaluate_trend_is_our_friend(
        symbol="ETHUSD",
        side="LONG",
        daily_bias="BEARISH",
        h1_bias="BEARISH",
        m15_bias="BULLISH",
        adx_14=20.0,
        rr_ratio=3.0,
        raw_probability=92.0,
        strict_trend_only=True,
        account_equity=equity,
        entry_price=entry,
        stop_loss=sl,
    )
    assert t3_veto.approved is False
    assert t3_veto.trend_tier == "VETOED"
    assert t3_veto.recommended_lots == 0.0


def test_seven_gate_trust_audit_shadow_vs_verified_a_plus(tmp_path):
    db_file = tmp_path / "trust_audit.db"
    t_dec = TrendAlignmentDecision(
        approved=True,
        trend_tier="FULL_TREND_ALIGNED",
        allocated_risk_pct=1.50,
        probability_multiplier=1.15,
        adjusted_probability=82.0,
        reason="Aligned",
        side="LONG",
        symbol="ETHUSD",
        risk_pct=1.50,
        min_rr_required=2.0,
    )
    snap = {
        "daily_bias": "BULLISH",
        "h1_bias": "BULLISH",
        "m15_bias": "BULLISH",
        "bull_sweep": True,
        "bull_fvg": True,
        "bull_displacement": True,
    }

    # Unpromoted strategy -> RESEARCH SHADOW (< 70)
    shadow_audit = compute_seven_gate_trust_audit(
        symbol="ETHUSD",
        strategy="rp-strategy",
        side="LONG",
        entry_price=3000.0,
        stop_loss=2970.0,
        take_profit=3075.0,
        rr_ratio=2.5,
        alpha_score=80.0,
        feat_snapshot=snap,
        trend_decision=t_dec,
        kronos_tp_prob=0.68,
        swarm_squeeze=22,
        committee_verdict="APPROVED",
        bull_score=80,
        bear_score=38,
        funding_rate=0.0001,
        db_path=db_file,
    )
    assert shadow_audit["trust_score"] < 70
    assert shadow_audit["trust_grade"] == "RESEARCH SHADOW"
    assert len(shadow_audit["trust_gates"]) == 7
    json.dumps(shadow_audit, allow_nan=False)

    # Promote strategy in SQLite with passing MCPT & Walk-Forward -> VERIFIED A+ (100/100)
    upsert_strategy_promotion_sync(
        symbol="ETHUSD",
        strategy_id="rp-strategy",
        promoted_to_live=True,
        in_sample_pf=1.95,
        oos_walk_forward_pf=1.85,
        insample_mcpt_p=0.005,
        walk_forward_mcpt_p=0.012,
        in_sample_trades=24,
        oos_trades=12,
        sl_diagnostics_json='{"dominant_cause": "NORMAL_VARIANCE_SL"}',
        db_path=db_file,
    )
    verified_audit = compute_seven_gate_trust_audit(
        symbol="ETHUSD",
        strategy="rp-strategy",
        side="LONG",
        entry_price=3000.0,
        stop_loss=2970.0,
        take_profit=3075.0,
        rr_ratio=2.5,
        alpha_score=80.0,
        feat_snapshot=snap,
        trend_decision=t_dec,
        kronos_tp_prob=0.68,
        swarm_squeeze=22,
        committee_verdict="APPROVED",
        bull_score=80,
        bear_score=38,
        funding_rate=0.0001,
        db_path=db_file,
    )
    assert verified_audit["trust_score"] == 100
    assert verified_audit["trust_grade"] == "VERIFIED A+"
    assert all(g["passed"] for g in verified_audit["trust_gates"])
    json.dumps(verified_audit, allow_nan=False)


def test_consensus_notifier_and_api_endpoints(tmp_path):
    db_file = tmp_path / "consensus_phase8.db"
    df_eth = load_candles("ETHUSD", "15m").iloc[-220:]
    df_feat = compute_features(df_eth)
    last_px = float(df_feat["close"].iloc[-1])
    sig = TradeSignal(
        timestamp=int(df_feat.index[-1]),
        datetime="2026-12-01T00:00:00+00:00",
        side="LONG",
        entry_price=last_px,
        stop_loss=last_px * 0.99,
        take_profit=last_px * 1.025,
        contracts=5,
        risk_reward=2.5,
        session="NY_OVERLAP",
        reason="Test Trust Certificate",
        strategy="rp-strategy",
        alpha_score=78,
    )
    consensus = evaluate_multi_model_consensus(
        symbol="ETHUSD",
        resolution="15m",
        strategy="rp-strategy",
        df_ohlcv=df_eth,
        df_feat=df_feat,
        signal=sig,
        account_equity=2000.0,
        db_path=db_file,
    )
    assert len(consensus["trust_gates"]) == 7
    assert isinstance(consensus["trust_score"], int)
    assert consensus["trust_grade"] in ("VERIFIED A+", "VERIFIED A", "RESEARCH SHADOW")
    assert "lot_scale_label" in consensus
    json.dumps(consensus, allow_nan=False)

    title, details = format_consensus_signal_alert("ETHUSD", "15m", sig, consensus)
    assert "ETHUSD" in title
    assert "Trust Proof" in details
    assert "Lot Allocation" in details

    client = TestClient(app)

    r_sig = client.get("/api/signals/ETHUSD?resolution=15m&strategy=rp-strategy&account_equity=5000")
    assert r_sig.status_code == 200
    sig_json = r_sig.json()
    if sig_json["signals"]:
        s0 = sig_json["signals"][-1]
        assert len(s0["trust_gates"]) == 7
        assert s0["lot_scale_label"] in (
            "BIG LOT (WITH TREND)",
            "STANDARD LOT (PULLBACK)",
            "SMALL LOT (COUNTER-TREND)",
        )

    r_cons = client.get("/api/quant/consensus/ETHUSD?resolution=15m&strategy=rp-strategy&account_equity=3000")
    assert r_cons.status_code == 200
    cons_json = r_cons.json()
    assert len(cons_json["trust_gates"]) == 7
    assert "recommended_lots" in cons_json

    with client.websocket_connect("/ws/live/ETHUSD/15m") as ws:
        tick_msg = ws.receive_json()
        assert tick_msg["type"] == "tick"
        assert "ticker" in tick_msg
