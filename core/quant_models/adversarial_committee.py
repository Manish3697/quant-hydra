"""
Quant Hydra — core/quant_models/adversarial_committee.py
==========================================================
Pillar 3: TradingAgents-inspired Adversarial Bull/Bear Debate Engine,
3-Tier Risk Committee Sizing, and Settle-and-Reflect Post-Mortem Memory.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence

import numpy as np

from core.quant_models.kronos_forecaster import KronosForecastResult
from core.quant_models.market_swarm import MarketSwarmResult
from core.storage import get_recent_decision_memory_sync

CommitteeVerdict = Literal["APPROVED", "REDUCED_SIZE", "VETOED"]


def format_post_mortem_lesson(
    *,
    symbol: str,
    strategy: str,
    side: str,
    session: str,
    regime: str,
    exit_reason: str,
    r_multiple: float,
    net_pnl: float,
) -> tuple[str, str]:
    """Build `(outcome, lesson_text)` for `decision_memory` upon trade settlement."""
    if r_multiple > 0.05:
        outcome = "WIN"
        lesson = (
            f"WIN ({r_multiple:+.2f}R, ${net_pnl:+.2f}) on {symbol} {side} in {session}/{regime} "
            f"via {exit_reason} [{strategy}] — setup validated."
        )
    elif r_multiple < -0.05:
        outcome = "LOSS"
        diag = (
            "tighten chop filter / reduce risk size"
            if regime == "Sideways"
            else "check liquidity sweep alignment before entry"
        )
        lesson = (
            f"LOSS ({r_multiple:+.2f}R, ${net_pnl:+.2f}) on {symbol} {side} in {session}/{regime} "
            f"via {exit_reason} [{strategy}] — {diag}."
        )
    else:
        outcome = "BREAKEVEN"
        lesson = (
            f"FLAT ({r_multiple:+.2f}R, ${net_pnl:+.2f}) on {symbol} {side} in {session}/{regime} "
            f"via {exit_reason} [{strategy}]."
        )
    return outcome, lesson


@dataclass
class AdversarialDebateResult:
    bull_score: int
    bear_score: int
    memory_adjustment: int
    net_conviction: int
    committee_verdict: CommitteeVerdict
    bull_arguments: List[str]
    bear_counter_arguments: List[str]
    recommended_risk_pct: float
    risk_tiers: Dict[str, float]
    lessons_considered: int
    indicator_regime_mode: str = "TRANSITIONAL"
    trend_tier: str = "MAJOR_ALIGNED_PULLBACK"
    probability_multiplier: float = 1.0
    bull_analyst_approved: bool = False
    bear_critic_approved: bool = False
    two_r_unlocked: bool = False
    two_r_gate_reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AdversarialCommittee:
    """
    Adversarial Bull vs. Bear Debate + 3-Tier Risk Sizing + Decision Memory
    adjuster inspired by `TauricResearch/TradingAgents`.
    """

    def evaluate(
        self,
        *,
        symbol: str,
        strategy: str,
        side: Literal["LONG", "SHORT"],
        alpha_score: int,
        features: Dict[str, Any],
        kronos: KronosForecastResult,
        swarm: MarketSwarmResult,
        ticker: Optional[Dict[str, Any]] = None,
        drawdown_pct: float = 0.0,
        recent_lessons: Optional[Sequence[Dict[str, Any]]] = None,
        db_path: Optional[Path] = None,
        trend_decision: Optional[Any] = None,
    ) -> AdversarialDebateResult:
        """Run Bull/Bear adversarial scoring, apply memory adjustment, and size risk."""
        tkr = ticker or {}
        adx = float(features.get("adx_14") if features.get("adx_14") is not None else 18.0)
        rsi = float(features.get("rsi_14") if features.get("rsi_14") is not None else 50.0)
        mtf = bool(features.get("mtf_trend_aligned", False))
        vol_z = float(features.get("volume_zscore_20") or 0.0)
        ret_z = float(features.get("return_zscore_20") or 0.0)
        sess = str(features.get("session") or "OFF_PEAK")
        regime = str(features.get("regime") or ("Uptrend" if side == "LONG" and adx >= 20 else "Downtrend" if side == "SHORT" and adx >= 20 else "Sideways"))
        bull_conf = bool(features.get("bull_sweep") or features.get("bull_fvg") or features.get("bull_displacement"))
        bear_conf = bool(features.get("bear_sweep") or features.get("bear_fvg") or features.get("bear_displacement"))
        funding = float(tkr.get("funding_rate") or 0.0)
        indicator_mode = (
            "TREND_FOLLOWING" if adx >= 22.0 else ("MEAN_REVERSION" if adx < 18.0 else "TRANSITIONAL")
        )

        bull_args: List[str] = []
        bear_args: List[str] = []
        bull_pts = 0.0
        bear_pts = 0.0

        # ── Bull Case Construction ──────────────────────────────────────────
        alpha_pts = float(np.clip(alpha_score * 0.45, 10.0, 45.0))
        bull_pts += alpha_pts
        bull_args.append(f"{strategy} {side} setup carries Alpha Score {int(alpha_score)}/100.")

        if mtf:
            bull_pts += 14.0
            bull_args.append("1H multi-timeframe EMA21/EMA50 trend aligns with trade direction.")

        if adx >= 22.0:
            bull_pts += 12.0
            bull_args.append(f"Strong directional trend expansion confirmed (ADX {adx:.1f} >= 22).")
        elif adx >= 18.0:
            bull_pts += 6.0
            bull_args.append(f"Constructive trend strength present (ADX {adx:.1f}).")

        if kronos.tp_before_sl_prob >= 0.50:
            bull_pts += 15.0
            bull_args.append(
                f"Kronos probabilistic cone favors target ({kronos.tp_before_sl_prob * 100:.1f}% P(TP before SL), drift {kronos.expected_drift_pct:+.2f}%)."
            )
        elif kronos.tp_before_sl_prob >= 0.42:
            bull_pts += 8.0
            bull_args.append(f"Kronos P(TP before SL) sits at viable {kronos.tp_before_sl_prob * 100:.1f}%.")

        aligned_squeeze = (
            (side == "LONG" and swarm.squeeze_score >= 15)
            or (side == "SHORT" and swarm.squeeze_score <= -15)
        )
        if aligned_squeeze:
            pts = 12.0 if abs(swarm.squeeze_score) >= 30 else 7.0
            bull_pts += pts
            bull_args.append(
                f"MiroFish Swarm squeeze score ({swarm.squeeze_score:+d}) via {swarm.dominant_cohort} supports {side}."
            )

        if vol_z >= 0.8:
            bull_pts += 6.0
            bull_args.append(f"Volume impulse elevated at {vol_z:+.2f}σ above 20-bar mean.")
        if (side == "LONG" and bull_conf) or (side == "SHORT" and bear_conf):
            bull_pts += 6.0
            bull_args.append("Active liquidity sweep / Fair Value Gap confluence detected.")
        if sess in ("LONDON", "NY_OVERLAP"):
            bull_pts += 4.0

        # ── Bear Counter-Case Opposition Checks ─────────────────────────────
        if not mtf:
            bear_pts += 20.0
            bear_args.append("1H higher-timeframe trend diverges against execution direction.")

        if side == "LONG" and funding > 0.03:
            bear_pts += 22.0
            bear_args.append(f"8h funding crowded positive ({funding:+.4f}%) — long squeeze/flush risk.")
        elif side == "SHORT" and funding < -0.03:
            bear_pts += 22.0
            bear_args.append(f"8h funding crowded negative ({funding:+.4f}%) — short-covering squeeze risk.")

        if kronos.tp_before_sl_prob < 0.42:
            bear_pts += 26.0
            bear_args.append(
                f"Kronos P(TP before SL) = {kronos.tp_before_sl_prob * 100:.1f}% (< 42% minimum barrier odds)."
            )

        if (side == "LONG" and kronos.forecast_regime == "Bearish Expansion") or (
            side == "SHORT" and kronos.forecast_regime == "Bullish Expansion"
        ):
            bear_pts += 12.0
            bear_args.append(f"Kronos 3h cone projects opposing regime ({kronos.forecast_regime}).")

        adverse_squeeze = (
            (side == "LONG" and swarm.squeeze_score <= -20)
            or (side == "SHORT" and swarm.squeeze_score >= 20)
        )
        if adverse_squeeze:
            bear_pts += 20.0
            bear_args.append(
                f"Adverse MiroFish Swarm flow ({swarm.squeeze_score:+d}) shows {swarm.dominant_cohort} leaning opposite."
            )

        if adx < 18.0:
            # Regime-gated Mean-Reversion Chop Mode: weight sweeps & oscillator extremes, mute trend chase
            bear_pts += 16.0
            bear_args.append(f"ADX {adx:.1f} < 18 activates Mean-Reversion mode — breakout chasing penalized.")
            if (side == "LONG" and (features.get("bull_sweep") or rsi <= 35.0)) or (
                side == "SHORT" and (features.get("bear_sweep") or rsi >= 65.0)
            ):
                bull_pts += 10.0
                bull_args.append(f"Mean-Reversion liquidity sweep / RSI ({rsi:.1f}) supports bounce.")
        elif indicator_mode == "TREND_FOLLOWING":
            # Regime-gated Trend-Following Mode (ADX >= 22): mute overbought/oversold fade penalties
            bull_args.append(f"Trend-Following router active (ADX {adx:.1f} >= 22): RSI fade warnings muted.")

        if indicator_mode != "TREND_FOLLOWING":
            if (side == "LONG" and ret_z > 2.0) or (side == "SHORT" and ret_z < -2.0):
                bear_pts += 10.0
                bear_args.append(f"Return Z-score overextended ({ret_z:+.2f}σ) — pullback hazard.")

        # Apply TrendAlignmentDecision boost/penalty cleanly
        t_tier = getattr(trend_decision, "trend_tier", "MAJOR_ALIGNED_PULLBACK")
        t_mult = float(getattr(trend_decision, "probability_multiplier", 1.0))
        if trend_decision is not None:
            if not getattr(trend_decision, "approved", True):
                bear_pts += 35.0
                bear_args.append(str(getattr(trend_decision, "reason", "Trend Gatekeeper VETO")))
            elif t_tier == "FULL_TREND_ALIGNED":
                bull_pts += 12.0
                bull_args.append(f"Trend Gatekeeper Tier 1 FULL_TREND_ALIGNED ({t_mult:.2f}x weight).")
            elif t_tier == "COUNTER_TREND":
                bear_pts += 16.0
                bear_args.append(f"Counter-trend penalty ({t_mult:.2f}x prob) & 0.25% max risk cap.")

        # ── Settle-and-Reflect Post-Mortem Memory ───────────────────────────
        lessons = (
            list(recent_lessons)
            if recent_lessons is not None
            else get_recent_decision_memory_sync(symbol, strategy=strategy, limit=10, db_path=db_path)
        )

        same_ctx = [
            l for l in lessons if str(l.get("session")) == sess and str(l.get("regime")) == regime
        ]
        consec_same_losses = 0
        for l in same_ctx:
            if str(l.get("outcome")) == "LOSS" or float(l.get("r_multiple", 0.0)) < 0:
                consec_same_losses += 1
            else:
                break

        consec_any_losses = 0
        for l in lessons:
            if str(l.get("outcome")) == "LOSS" or float(l.get("r_multiple", 0.0)) < 0:
                consec_any_losses += 1
            else:
                break

        memory_adj = 0
        if consec_same_losses >= 2:
            memory_adj = max(-15, -(consec_same_losses * 5 + 5))
            bear_args.append(
                f"Decision Memory penalty ({memory_adj:+d}): {consec_same_losses} consecutive losses recorded in {sess}/{regime}."
            )
        elif consec_any_losses >= 3:
            memory_adj = -8
            bear_args.append(
                f"Decision Memory caution ({memory_adj:+d}): {consec_any_losses} recent strategy losses in cold streak."
            )
        elif len(same_ctx) >= 2:
            wins_same = sum(1 for l in same_ctx[:4] if float(l.get("r_multiple", 0.0)) > 0)
            avg_r_same = sum(float(l.get("r_multiple", 0.0)) for l in same_ctx[:4]) / min(4, len(same_ctx))
            if wins_same >= 2 and avg_r_same > 0.3:
                memory_adj = min(10, 4 + wins_same * 2)
                bull_args.append(
                    f"Decision Memory boost ({memory_adj:+d}): {wins_same} recent wins (avg {avg_r_same:+.2f}R) in {sess}/{regime}."
                )

        if not bear_args:
            bear_args.append("No major structural or crowding hazards flagged; monitor standard intrabar noise.")

        bull_score = int(np.clip(round(bull_pts), 0, 100))
        bear_score = int(np.clip(round(bear_pts), 0, 100))
        net_conviction = int(np.clip(bull_score - bear_score + memory_adj, -100, 100))

        if trend_decision is not None and not getattr(trend_decision, "approved", True):
            verdict: CommitteeVerdict = "VETOED"
        elif net_conviction >= 15 and bear_score < 60:
            verdict = "APPROVED"
        elif net_conviction >= 0 and bear_score < 70:
            verdict = "REDUCED_SIZE"
        else:
            verdict = "VETOED"

        # 3-Tier Risk Committee Sizing (Conservative 0.25% / Neutral 0.50% / Aggressive 1.00%)
        dd_throttle = 0.5 if drawdown_pct >= 5.0 else (0.75 if drawdown_pct >= 2.5 else 1.0)
        risk_tiers = {
            "conservative": round(0.25 * dd_throttle, 2),
            "neutral": round(0.50 * dd_throttle, 2),
            "aggressive": round(1.00 * dd_throttle, 2),
        }
        if verdict == "VETOED":
            rec_risk = 0.0
        elif verdict == "REDUCED_SIZE":
            rec_risk = risk_tiers["conservative"]
        elif net_conviction >= 45:
            rec_risk = risk_tiers["aggressive"]
        else:
            rec_risk = risk_tiers["neutral"]

        if trend_decision is not None and getattr(trend_decision, "approved", True):
            cap = float(getattr(trend_decision, "allocated_risk_pct", rec_risk))
            rec_risk = round(min(rec_risk, cap) if t_tier == "COUNTER_TREND" else min(cap, max(rec_risk, 0.25)), 2)

        bull_analyst_approved = bull_score >= 55
        bear_critic_approved = (bear_score < 45) and (net_conviction >= 20) and (verdict == "APPROVED")
        two_r_unlocked = bool(bull_analyst_approved and bear_critic_approved)
        if two_r_unlocked:
            gate_reason = f"2.0R UNLOCKED: Bull Analyst ({bull_score}) & Bear Critic ({bear_score}) both approve."
        else:
            missing_parts = []
            if not bull_analyst_approved:
                missing_parts.append(f"Bull Analyst ({bull_score} < 55)")
            if not bear_critic_approved:
                missing_parts.append(f"Bear Critic risk/verdict ({bear_score}, {verdict})")
            gate_reason = f"2.0R LOCKED (1.0R max): Awaiting {', '.join(missing_parts)}."

        return AdversarialDebateResult(
            bull_score=bull_score,
            bear_score=bear_score,
            memory_adjustment=int(memory_adj),
            net_conviction=net_conviction,
            committee_verdict=verdict,
            bull_arguments=bull_args,
            bear_counter_arguments=bear_args,
            recommended_risk_pct=rec_risk,
            risk_tiers=risk_tiers,
            lessons_considered=len(lessons),
            indicator_regime_mode=indicator_mode,
            trend_tier=t_tier,
            probability_multiplier=t_mult,
            bull_analyst_approved=bull_analyst_approved,
            bear_critic_approved=bear_critic_approved,
            two_r_unlocked=two_r_unlocked,
            two_r_gate_reason=gate_reason,
        )
