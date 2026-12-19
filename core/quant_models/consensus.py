"""
Quant Hydra — core/quant_models/consensus.py
============================================
Unified 4-Pillar Consensus Orchestrator combining:
    • Pillar 1: KronosProbabilisticForecaster
    • Pillar 2: MarketSwarmSimulator
    • Pillar 3: AdversarialCommittee + Decision Memory
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

import pandas as pd

from core.quant_models.adversarial_committee import AdversarialCommittee
from core.quant_models.kronos_forecaster import KronosProbabilisticForecaster
from core.quant_models.market_swarm import MarketSwarmSimulator
from core.storage import (
    get_evolution_runs_sync,
    get_recent_decision_memory_sync,
    get_strategy_promotions_sync,
)
from core.strategies import resolve_strategy_id
from core.strategies.base import TradeSignal
from risk.gatekeeper import TrendAlignmentDecision, evaluate_trend_is_our_friend

_DEFAULT_KRONOS = KronosProbabilisticForecaster(lookback=128, horizon=12, n_paths=60)
_DEFAULT_SWARM = MarketSwarmSimulator(n_steps=20)
_DEFAULT_COMMITTEE = AdversarialCommittee()


def _finite_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else float(default)
    except Exception:
        return float(default)


def _lookup_strategy_validation(
    symbol: str,
    strategy: str,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Query SQLite strategy_promotions (and evolution_runs fallback) across alias variants."""
    sym = str(symbol or "ETHUSD").upper()
    canon = resolve_strategy_id(strategy or "rp-strategy")
    candidates = []
    for s in (strategy, canon, canon.replace("-", "_"), canon.replace("_", "-")):
        if s and s not in candidates:
            candidates.append(s)

    best: Dict[str, Any] = {
        "promoted_to_live": False,
        "oos_walk_forward_pf": 0.0,
        "insample_mcpt_p": 1.0,
        "walk_forward_mcpt_p": 1.0,
        "source": "none",
    }
    try:
        for cand_strat in candidates:
            promos = get_strategy_promotions_sync(symbol=sym, strategy_id=cand_strat, db_path=db_path)
            if promos:
                p0 = promos[0]
                return {
                    "promoted_to_live": bool(p0.get("promoted_to_live", False)),
                    "oos_walk_forward_pf": _finite_float(p0.get("oos_walk_forward_pf", 0.0), 0.0),
                    "insample_mcpt_p": _finite_float(p0.get("insample_mcpt_p", 1.0), 1.0),
                    "walk_forward_mcpt_p": _finite_float(p0.get("walk_forward_mcpt_p", 1.0), 1.0),
                    "source": "strategy_promotions",
                }
        for cand_strat in candidates:
            runs = get_evolution_runs_sync(symbol=sym, strategy_id=cand_strat, limit=1, db_path=db_path)
            if runs:
                r0 = runs[0]
                return {
                    "promoted_to_live": str(r0.get("status", "")) == "LIVE_PROMOTED",
                    "oos_walk_forward_pf": _finite_float(r0.get("oos_walk_forward_pf", 0.0), 0.0),
                    "insample_mcpt_p": _finite_float(r0.get("insample_mcpt_p", 1.0), 1.0),
                    "walk_forward_mcpt_p": _finite_float(r0.get("walk_forward_mcpt_p", 1.0), 1.0),
                    "source": "evolution_runs",
                }
    except Exception:
        pass
    return best


def compute_seven_gate_trust_audit(
    *,
    symbol: str,
    strategy: str,
    side: Literal["LONG", "SHORT"],
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    rr_ratio: float,
    alpha_score: float,
    feat_snapshot: Dict[str, Any],
    trend_decision: TrendAlignmentDecision,
    kronos_tp_prob: Optional[float] = None,
    swarm_squeeze: Optional[int] = None,
    committee_verdict: Optional[str] = None,
    bull_score: Optional[int] = None,
    bear_score: Optional[int] = None,
    funding_rate: float = 0.0,
    signal_metadata: Optional[Dict[str, Any]] = None,
    validation_info: Optional[Dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Compute deterministic 7-Gate Signal Trust & Proof Certificate:
      1. Multi-Timeframe Alignment (16 pts)
      2. Valid Structure & Liquidity Sweep / FVG (14 pts)
      3. 4-Pillar Consensus Agreement (14 pts)
      4. Statistical Edge (MCPT p <= 0.05) (16 pts)
      5. Walk-Forward OOS Profit Factor >= 1.25 (16 pts)
      6. SL/TP Geometry & Minimum R:R (14 pts)
      7. Derivatives & Crowd Alignment (10 pts)
    """
    meta = dict(signal_metadata or {})
    d_bias = str(feat_snapshot.get("daily_bias", "NEUTRAL") or "NEUTRAL").upper()
    h_bias = str(feat_snapshot.get("h1_bias", "NEUTRAL") or "NEUTRAL").upper()
    m_bias = str(feat_snapshot.get("m15_bias", "NEUTRAL") or "NEUTRAL").upper()

    # Gate 1: MTF Alignment (max 16)
    g1_pass = bool(trend_decision.approved and trend_decision.trend_tier in ("FULL_TREND_ALIGNED", "MAJOR_ALIGNED_PULLBACK"))
    g1_score = 16 if (trend_decision.approved and trend_decision.trend_tier == "FULL_TREND_ALIGNED") else (12 if g1_pass else 0)
    g1_actual = f"1D {d_bias} · 1H {h_bias} · 15m {m_bias} ({trend_decision.trend_tier})"

    # Gate 2: Valid Structure & Liquidity Sweep / FVG (max 14)
    if side == "LONG":
        has_sweep = bool(feat_snapshot.get("bull_sweep", False) or meta.get("bull_sweep") or meta.get("sweep_detected"))
        has_fvg = bool(feat_snapshot.get("bull_fvg", False) or feat_snapshot.get("bull_displacement", False) or meta.get("bull_fvg") or meta.get("displacement"))
    else:
        has_sweep = bool(feat_snapshot.get("bear_sweep", False) or meta.get("bear_sweep") or meta.get("sweep_detected"))
        has_fvg = bool(feat_snapshot.get("bear_fvg", False) or feat_snapshot.get("bear_displacement", False) or meta.get("bear_fvg") or meta.get("displacement"))

    g2_pass = has_sweep or has_fvg
    g2_score = 14 if (has_sweep and has_fvg) else (11 if g2_pass else 0)
    g2_parts = []
    if has_sweep:
        g2_parts.append("Sweep Confirmed")
    if has_fvg:
        g2_parts.append("FVG / Displacement")
    g2_actual = " + ".join(g2_parts) if g2_parts else "No active sweep or FVG displacement on bar"

    # Gate 3: 4-Pillar Consensus Agreement (max 14)
    if kronos_tp_prob is not None and committee_verdict is not None:
        p_tp = _finite_float(kronos_tp_prob, 0.5)
        verdict_s = str(committee_verdict).upper()
        b_s = int(bull_score or 0)
        br_s = int(bear_score or 0)
        g3_pass = verdict_s != "VETOED" and (p_tp >= 0.50 or verdict_s == "APPROVED")
        g3_score = 14 if (verdict_s == "APPROVED" and p_tp >= 0.55) else (11 if g3_pass else 0)
        g3_actual = f"{verdict_s} · Kronos {p_tp * 100.0:.1f}% · Bull {b_s} vs Bear {br_s}"
    else:
        a_s = _finite_float(alpha_score, 50.0)
        g3_pass = a_s >= 60.0 and trend_decision.approved
        g3_score = 14 if (a_s >= 72.0 and trend_decision.approved) else (11 if g3_pass else 0)
        g3_actual = f"Alpha Score {a_s:.0f}/100 ({'Aligned' if trend_decision.approved else 'Blocked'})"

    # Gates 4 & 5: SQLite MCPT Permutation + Walk-Forward OOS PF
    val = validation_info if validation_info is not None else _lookup_strategy_validation(symbol, strategy, db_path=db_path)
    is_p = _finite_float(val.get("insample_mcpt_p", 1.0), 1.0)
    wf_p = _finite_float(val.get("walk_forward_mcpt_p", 1.0), 1.0)
    oos_pf = _finite_float(val.get("oos_walk_forward_pf", 0.0), 0.0)
    has_stat = val.get("source", "none") != "none"

    g4_pass = has_stat and wf_p <= 0.05 and is_p <= 0.05
    g4_score = 16 if g4_pass else (8 if (has_stat and (is_p <= 0.05 or wf_p <= 0.10)) else 0)
    g4_actual = f"WF p={wf_p:.4f} · IS p={is_p:.4f}" if has_stat else "No evolution MCPT run yet"

    g5_pass = has_stat and oos_pf >= 1.25
    g5_score = 16 if g5_pass else (8 if (has_stat and oos_pf >= 1.05) else 0)
    g5_actual = f"OOS PF {oos_pf:.2f}" if has_stat else "No OOS walk-forward run yet"

    # Gate 6: SL/TP Geometry & Dynamic R:R Validity (max 14)
    ep = _finite_float(entry_price, 0.0)
    sl = _finite_float(stop_loss, 0.0)
    tp = _finite_float(take_profit, 0.0)
    rr = _finite_float(rr_ratio, 0.0)
    min_rr = _finite_float(trend_decision.min_rr_required, 0.0)
    valid_geom = (ep > 0 and sl > 0 and tp > 0) and (
        (sl < ep < tp) if side == "LONG" else (tp < ep < sl)
    )
    g6_pass = bool(valid_geom and (rr >= min_rr if min_rr > 0 else rr > 0.1))
    g6_score = 14 if g6_pass else 0
    rr_req_txt = f"min {min_rr:.1f}R" if min_rr > 0 else "R:R Freedom"
    g6_actual = f"R:R {rr:.2f}R ({rr_req_txt} · {'Valid SL/TP' if valid_geom else 'Invalid SL/TP'})"

    # Gate 7: Derivatives & Crowd Alignment (max 10)
    fr = _finite_float(funding_rate, 0.0)
    sq = int(swarm_squeeze) if swarm_squeeze is not None else 0
    if swarm_squeeze is not None:
        not_opposing_crowd = (sq >= -25) if side == "LONG" else (sq <= 25)
    else:
        not_opposing_crowd = (fr <= 0.001) if side == "LONG" else (fr >= -0.001)
    g7_pass = bool(not_opposing_crowd)
    g7_score = 10 if g7_pass else 0
    g7_actual = (
        f"Squeeze {sq:+d} · Funding {fr * 100:.3f}%"
        if swarm_squeeze is not None
        else f"Funding {fr * 100:.3f}%"
    )

    gates: List[Dict[str, Any]] = [
        {
            "gate_number": 1,
            "id": "mtf_alignment",
            "name": "MTF Trend Alignment",
            "passed": g1_pass,
            "score": g1_score,
            "max_score": 16,
            "actual_value": g1_actual,
            "requirement": "1D & 1H aligned (FULL_TREND_ALIGNED or PULLBACK)",
            "explanation": (
                "Signal moves with the major 1D/1H trend hierarchy."
                if g1_pass
                else "Signal fights the major 1D/1H trend direction or is vetoed."
            ),
        },
        {
            "gate_number": 2,
            "id": "structure_sweep",
            "name": "Valid Structure & Sweep/FVG",
            "passed": g2_pass,
            "score": g2_score,
            "max_score": 14,
            "actual_value": g2_actual,
            "requirement": "Liquidity Sweep, Fair Value Gap, or 1.5x ATR Displacement",
            "explanation": (
                "Backed by institutional stop-sweep and/or strong displacement imbalance."
                if g2_pass
                else "Lacks a clean liquidity sweep or strong Fair Value Gap confirmation."
            ),
        },
        {
            "gate_number": 3,
            "id": "four_pillar_consensus",
            "name": "4-Pillar Consensus Agreement",
            "passed": g3_pass,
            "score": g3_score,
            "max_score": 14,
            "actual_value": g3_actual,
            "requirement": "Kronos >= 50% TP prob & Adversarial Committee not VETOED",
            "explanation": (
                "Monte-Carlo forecaster and Bull/Bear Committee support execution."
                if g3_pass
                else "Committee flagged excessive risk or weak probabilistic edge."
            ),
        },
        {
            "gate_number": 4,
            "id": "mcpt_statistical_edge",
            "name": "Statistical Edge (MCPT p-value)",
            "passed": g4_pass,
            "score": g4_score,
            "max_score": 16,
            "actual_value": g4_actual,
            "requirement": "Walk-Forward & In-Sample MCPT p <= 0.05",
            "explanation": (
                "Outperforms 95%+ of randomized market bar permutations (real structural edge)."
                if g4_pass
                else "Has not yet beaten shuffled random-bar Monte Carlo tests in Strategy Evolution."
            ),
        },
        {
            "gate_number": 5,
            "id": "walk_forward_oos_pf",
            "name": "Walk-Forward OOS Profit Factor",
            "passed": g5_pass,
            "score": g5_score,
            "max_score": 16,
            "actual_value": g5_actual,
            "requirement": "Unseen Out-of-Sample Profit Factor >= 1.25",
            "explanation": (
                "Maintains durable profitability on unseen out-of-sample history."
                if g5_pass
                else "Out-of-sample profit factor below 1.25 promotion threshold."
            ),
        },
        {
            "gate_number": 6,
            "id": "geometry_min_rr",
            "name": "SL/TP Geometry & Min R:R",
            "passed": g6_pass,
            "score": g6_score,
            "max_score": 14,
            "actual_value": g6_actual,
            "requirement": f"Valid SL/Entry/TP bracket & R:R >= {min_rr:.1f}R",
            "explanation": (
                "Stop-loss & target geometry guarantee asymmetric reward over risk."
                if g6_pass
                else "Reward-to-risk falls below the Trend Tier minimum requirement."
            ),
        },
        {
            "gate_number": 7,
            "id": "derivatives_crowd",
            "name": "Derivatives & Crowd Alignment",
            "passed": g7_pass,
            "score": g7_score,
            "max_score": 10,
            "actual_value": g7_actual,
            "requirement": "Squeeze & funding avoid adverse crowd trap",
            "explanation": (
                "Derivatives liquidation/funding landscape is supportive or neutral."
                if g7_pass
                else "Crowded positioning or funding headwind detected against signal side."
            ),
        },
    ]

    trust_score = int(max(0, min(100, sum(int(g["score"]) for g in gates))))
    trust_grade: Literal["VERIFIED A+", "VERIFIED A", "RESEARCH SHADOW"] = (
        "VERIFIED A+" if trust_score >= 85 else ("VERIFIED A" if trust_score >= 70 else "RESEARCH SHADOW")
    )
    return {
        "trust_score": trust_score,
        "trust_grade": trust_grade,
        "trust_gates": gates,
    }


def evaluate_multi_model_consensus(
    *,
    symbol: str,
    resolution: str,
    strategy: str,
    df_ohlcv: pd.DataFrame,
    df_feat: pd.DataFrame,
    signal: Optional[TradeSignal] = None,
    ticker: Optional[Dict[str, Any]] = None,
    resolution_seconds: int = 900,
    drawdown_pct: float = 0.0,
    recent_lessons: Optional[Sequence[Dict[str, Any]]] = None,
    db_path: Optional[Path] = None,
    kronos_model: Optional[KronosProbabilisticForecaster] = None,
    swarm_model: Optional[MarketSwarmSimulator] = None,
    committee_model: Optional[AdversarialCommittee] = None,
    strict_trend_only: bool = False,
    account_equity: float = 1000.0,
) -> Dict[str, Any]:
    """
    Evaluate Kronos + MiroFish Swarm + TradingAgents Committee on the terminal
    row of `df_ohlcv` / `df_feat` and return a JSON-serializable consensus payload.
    """
    if df_ohlcv.empty or df_feat.empty:
        raise ValueError("Cannot evaluate multi-model consensus on empty DataFrame.")

    k_engine = kronos_model or _DEFAULT_KRONOS
    s_engine = swarm_model or _DEFAULT_SWARM
    c_engine = committee_model or _DEFAULT_COMMITTEE

    last_row = df_feat.iloc[-1]
    curr_px = float(last_row["close"])
    atr = float(last_row["atr_14"]) if "atr_14" in last_row and pd.notna(last_row["atr_14"]) else curr_px * 0.005
    adx = float(last_row["adx_14"]) if "adx_14" in last_row and pd.notna(last_row["adx_14"]) else 18.0
    ema21 = float(last_row["ema_21"]) if "ema_21" in last_row and pd.notna(last_row["ema_21"]) else curr_px
    ema50 = float(last_row["ema_50"]) if "ema_50" in last_row and pd.notna(last_row["ema_50"]) else curr_px

    regime = (
        "Uptrend" if adx >= 20 and ema21 > ema50 else
        "Downtrend" if adx >= 20 and ema21 < ema50 else
        "Sideways"
    )
    feat_snapshot = {
        "adx_14": adx,
        "rsi_14": float(last_row.get("rsi_14", 50.0) or 50.0),
        "mtf_trend_aligned": bool(last_row.get("mtf_trend_aligned", False)),
        "daily_bias": str(last_row.get("daily_bias", "NEUTRAL") or "NEUTRAL"),
        "h1_bias": str(last_row.get("h1_bias", "NEUTRAL") or "NEUTRAL"),
        "m15_bias": str(last_row.get("m15_bias", "NEUTRAL") or "NEUTRAL"),
        "volume_zscore_20": float(last_row.get("volume_zscore_20", 0.0) or 0.0),
        "return_zscore_20": float(last_row.get("return_zscore_20", 0.0) or 0.0),
        "session": str(last_row.get("session", "OFF_PEAK")),
        "regime": regime,
        "bull_sweep": bool(last_row.get("bull_sweep", False)),
        "bear_sweep": bool(last_row.get("bear_sweep", False)),
        "bull_fvg": bool(last_row.get("bull_fvg", False)),
        "bear_fvg": bool(last_row.get("bear_fvg", False)),
        "bull_displacement": bool(last_row.get("bull_displacement", False)),
        "bear_displacement": bool(last_row.get("bear_displacement", False)),
    }

    if signal is not None:
        cand_side: Literal["LONG", "SHORT"] = signal.side
        cand_sl = float(signal.stop_loss)
        cand_tp = float(signal.take_profit)
        cand_alpha = int(signal.alpha_score)
        cand_strategy = signal.strategy or strategy
        is_synthetic = False
        sig_dict = signal.to_dict()
    else:
        cand_side = "LONG" if ema21 >= ema50 else "SHORT"
        cand_sl = curr_px - 1.5 * atr if cand_side == "LONG" else curr_px + 1.5 * atr
        cand_tp = curr_px + 3.75 * atr if cand_side == "LONG" else curr_px - 3.75 * atr
        cand_alpha = 52
        cand_strategy = strategy
        is_synthetic = True
        sig_dict = {
            "timestamp": int(df_ohlcv.index[-1]),
            "side": cand_side,
            "entry_price": round(curr_px, 4),
            "stop_loss": round(cand_sl, 4),
            "take_profit": round(cand_tp, 4),
            "alpha_score": cand_alpha,
            "strategy": cand_strategy,
            "session": feat_snapshot["session"],
            "reason": "Synthetic live probe (flat market equilibrium)",
        }

    kronos_res = k_engine.forecast(
        df_ohlcv,
        side=cand_side,
        stop_loss=cand_sl,
        take_profit=cand_tp,
        resolution_seconds=resolution_seconds,
    )
    swarm_res = s_engine.simulate(df_feat, ticker=ticker)

    lessons: List[Dict[str, Any]] = (
        list(recent_lessons)
        if recent_lessons is not None
        else get_recent_decision_memory_sync(symbol, strategy=cand_strategy, limit=10, db_path=db_path)
    )

    cand_entry = float(signal.entry_price) if signal is not None else curr_px
    cand_rr = (
        abs(cand_tp - cand_entry) / max(abs(cand_entry - cand_sl), 1e-9)
        if signal is None
        else float(signal.risk_reward)
    )
    blended_prob = round(0.55 * float(kronos_res.tp_before_sl_prob * 100.0) + 0.45 * float(cand_alpha), 2)
    trend_dec_initial = evaluate_trend_is_our_friend(
        symbol=symbol,
        side=cand_side,
        daily_bias=feat_snapshot["daily_bias"],
        h1_bias=feat_snapshot["h1_bias"],
        m15_bias=feat_snapshot["m15_bias"],
        adx_14=adx,
        rr_ratio=cand_rr,
        raw_probability=blended_prob,
        bar_idx=len(df_ohlcv) - 1,
        strict_trend_only=strict_trend_only,
        account_equity=account_equity,
        entry_price=cand_entry,
        stop_loss=cand_sl,
    )

    committee_res = c_engine.evaluate(
        symbol=symbol,
        strategy=cand_strategy,
        side=cand_side,
        alpha_score=cand_alpha,
        features=feat_snapshot,
        kronos=kronos_res,
        swarm=swarm_res,
        ticker=ticker,
        drawdown_pct=drawdown_pct,
        recent_lessons=lessons,
        db_path=db_path,
        trend_decision=trend_dec_initial,
    )

    funding_rate = _finite_float((ticker or {}).get("funding_rate", last_row.get("funding_rate", 0.0)), 0.0)
    trust_audit = compute_seven_gate_trust_audit(
        symbol=symbol,
        strategy=cand_strategy,
        side=cand_side,
        entry_price=cand_entry,
        stop_loss=cand_sl,
        take_profit=cand_tp,
        rr_ratio=cand_rr,
        alpha_score=cand_alpha,
        feat_snapshot=feat_snapshot,
        trend_decision=trend_dec_initial,
        kronos_tp_prob=_finite_float(kronos_res.tp_before_sl_prob, 0.5),
        swarm_squeeze=int(swarm_res.squeeze_score),
        committee_verdict=committee_res.committee_verdict,
        bull_score=committee_res.bull_score,
        bear_score=committee_res.bear_score,
        funding_rate=funding_rate,
        signal_metadata=(getattr(signal, "metadata", None) if signal is not None else None),
        db_path=db_path,
    )

    # Re-evaluate Trend Gatekeeper with Trust Score so Tier 1 ADX>=25 & Trust>=85 unlocks 2.00% Big Lot
    trend_dec = evaluate_trend_is_our_friend(
        symbol=symbol,
        side=cand_side,
        daily_bias=feat_snapshot["daily_bias"],
        h1_bias=feat_snapshot["h1_bias"],
        m15_bias=feat_snapshot["m15_bias"],
        adx_14=adx,
        rr_ratio=cand_rr,
        raw_probability=blended_prob,
        bar_idx=len(df_ohlcv) - 1,
        strict_trend_only=strict_trend_only,
        trust_score=float(trust_audit["trust_score"]),
        account_equity=account_equity,
        entry_price=cand_entry,
        stop_loss=cand_sl,
    )

    # If committee vetoed outright, zero out effective live lot allocation;
    # Enforce dual Bull Analyst + Bear Critic approval before unlocking 2.0R sizing
    dual_2r_unlocked = bool(committee_res.two_r_unlocked)
    if committee_res.committee_verdict == "VETOED" or not trend_dec.approved:
        effective_risk_pct = 0.0
        effective_risk_usd = 0.0
        effective_risk_inr = 0.0
        effective_lots = 0.0
        effective_qty = 0.0
    else:
        effective_risk_pct = float(trend_dec.risk_pct)
        if effective_risk_pct > 1.5 and not dual_2r_unlocked:
            effective_risk_pct = 1.50
            adj_sz = evaluate_trend_is_our_friend(
                symbol=symbol,
                side=cand_side,
                daily_bias=feat_snapshot["daily_bias"],
                h1_bias=feat_snapshot["h1_bias"],
                m15_bias=feat_snapshot["m15_bias"],
                adx_14=min(24.0, adx),
                rr_ratio=cand_rr,
                raw_probability=blended_prob,
                bar_idx=len(df_ohlcv) - 1,
                strict_trend_only=strict_trend_only,
                trust_score=float(trust_audit["trust_score"]),
                account_equity=account_equity,
                entry_price=cand_entry,
                stop_loss=cand_sl,
            )
            effective_risk_usd = float(adj_sz.risk_usd)
            effective_risk_inr = float(adj_sz.risk_inr)
            effective_lots = float(adj_sz.recommended_lots)
            effective_qty = float(adj_sz.recommended_qty)
        else:
            effective_risk_usd = float(trend_dec.risk_usd)
            effective_risk_inr = float(trend_dec.risk_inr)
            effective_lots = float(trend_dec.recommended_lots)
            effective_qty = float(trend_dec.recommended_qty)
        if committee_res.committee_verdict == "APPROVED":
            committee_res.recommended_risk_pct = effective_risk_pct

    sig_dict.update(
        {
            "trend_tier": trend_dec.trend_tier,
            "risk_pct": effective_risk_pct,
            "risk_usd": effective_risk_usd,
            "risk_inr": effective_risk_inr,
            "recommended_lots": effective_lots,
            "recommended_qty": effective_qty,
            "lot_scale_label": trend_dec.lot_scale_label,
            "probability_multiplier": trend_dec.probability_multiplier,
            "bull_analyst_approved": bool(committee_res.bull_analyst_approved),
            "bear_critic_approved": bool(committee_res.bear_critic_approved),
            "two_r_unlocked": dual_2r_unlocked,
            "two_r_gate_reason": str(committee_res.two_r_gate_reason),
            "trust_score": trust_audit["trust_score"],
            "trust_grade": trust_audit["trust_grade"],
            "trust_gates": trust_audit["trust_gates"],
        }
    )

    return {
        "symbol": symbol.upper(),
        "resolution": resolution,
        "strategy": cand_strategy,
        "evaluated_bar_ts": int(df_ohlcv.index[-1]),
        "is_synthetic_probe": is_synthetic,
        "active_signal": sig_dict,
        "kronos": kronos_res.to_dict(),
        "swarm": swarm_res.to_dict(),
        "committee": committee_res.to_dict(),
        "trend_alignment": trend_dec.to_dict(),
        "trend_tier": trend_dec.trend_tier,
        "allocated_risk_pct": effective_risk_pct,
        "risk_pct": effective_risk_pct,
        "risk_usd": effective_risk_usd,
        "risk_inr": effective_risk_inr,
        "recommended_lots": effective_lots,
        "recommended_qty": effective_qty,
        "lot_scale_label": trend_dec.lot_scale_label,
        "probability_multiplier": trend_dec.probability_multiplier,
        "bull_analyst_approved": bool(committee_res.bull_analyst_approved),
        "bear_critic_approved": bool(committee_res.bear_critic_approved),
        "two_r_unlocked": dual_2r_unlocked,
        "two_r_gate_reason": str(committee_res.two_r_gate_reason),
        "trust_score": trust_audit["trust_score"],
        "trust_grade": trust_audit["trust_grade"],
        "trust_gates": trust_audit["trust_gates"],
        "indicator_regime_mode": committee_res.indicator_regime_mode,
        "decision_memory": lessons,
    }
