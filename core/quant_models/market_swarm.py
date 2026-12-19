"""
Quant Hydra — core/quant_models/market_swarm.py
===============================================
Pillar 2: MiroFish-inspired Agent-Based Liquidity & Cascade Swarm Simulator.

Simulates 5 interacting trader cohorts across `20` micro-steps around current
price, orderbook spread, 8h funding rate, open interest, and nearby `20-bar H/L`
+ `FVG` liquidity pools in <5ms:
    1. Momentum Trend Followers (ADX > 22 & EMA aligned)
    2. Mean-Reversion Market Makers (fades extreme |Ret Z| > 2.0)
    3. Stop-Hunt Liquidity Providers (targets clustered 20-bar H/L & FVG pools)
    4. High-Leverage Retail Crowd (crowding / cascade on extreme funding >±0.03%)
    5. Funding-Rate Arbitrageurs (short perp premium / buy perp discount)
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

COHORT_MOMENTUM = "Momentum Trend Followers"
COHORT_MM = "Mean-Reversion Market Makers"
COHORT_STOPHUNT = "Stop-Hunt Liquidity Providers"
COHORT_RETAIL = "High-Leverage Retail Crowd"
COHORT_ARB = "Funding-Rate Arbitrageurs"


@dataclass
class MarketSwarmResult:
    squeeze_score: int
    dominant_cohort: str
    nearest_liquidity_magnet: float
    liquidity_pools: List[Dict[str, Any]]
    cohort_flows: Dict[str, float]
    swarm_thesis: str
    steps_simulated: int
    latency_ms: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _finite(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if np.isfinite(f) else default
    except (TypeError, ValueError):
        return default


class MarketSwarmSimulator:
    """
    Fast (<5ms) 20-step agent-cohort liquidity & cascade simulator inspired by
    `666ghj/MiroFish`.
    """

    def __init__(self, n_steps: int = 20) -> None:
        self.n_steps = max(5, int(n_steps))

    @staticmethod
    def _extract_liquidity_pools(
        df_feat: pd.DataFrame,
        curr_px: float,
        atr: float,
    ) -> List[Dict[str, Any]]:
        """Identify active 20-bar H/L and recent FVG liquidity magnets near price."""
        last = df_feat.iloc[-1]
        sh20 = _finite(last.get("swing_high_20"), curr_px + 2.0 * atr)
        sl20 = _finite(last.get("swing_low_20"), max(0.01, curr_px - 2.0 * atr))
        pools: List[Dict[str, Any]] = [
            {"label": "20-Bar High Stops (Shorts)", "price": round(sh20, 4), "bias": "above"},
            {"label": "20-Bar Low Stops (Longs)", "price": round(sl20, 4), "bias": "below"},
        ]

        if "fvg_top" in df_feat.columns and "fvg_bottom" in df_feat.columns:
            tail_fvg = df_feat.tail(24)
            valid_fvg = tail_fvg.dropna(subset=["fvg_top", "fvg_bottom"])
            if not valid_fvg.empty:
                f_row = valid_fvg.iloc[-1]
                f_mid = 0.5 * (_finite(f_row["fvg_top"]) + _finite(f_row["fvg_bottom"]))
                if f_mid > 0:
                    pools.append({
                        "label": "Recent FVG Midpoint",
                        "price": round(f_mid, 4),
                        "bias": "above" if f_mid >= curr_px else "below",
                    })
        return pools

    def simulate(
        self,
        df_feat: pd.DataFrame,
        ticker: Optional[Dict[str, Any]] = None,
    ) -> MarketSwarmResult:
        """
        Execute 20 micro-steps of 5-cohort interaction and synthesize cascade bias.
        """
        t0 = time.perf_counter()
        if df_feat.empty:
            raise ValueError("Cannot simulate swarm on empty features DataFrame.")

        row = df_feat.iloc[-1]
        tkr = ticker or {}
        curr_px = _finite(tkr.get("mark_price") or row.get("close"), _finite(row.get("close"), 1.0))
        atr = max(curr_px * 0.002, _finite(row.get("atr_14"), curr_px * 0.005))
        adx = _finite(row.get("adx_14"), 18.0)
        ema21 = _finite(row.get("ema_21"), curr_px)
        ema50 = _finite(row.get("ema_50"), curr_px)
        ret_z = _finite(row.get("return_zscore_20"), 0.0)
        vol_z = _finite(row.get("volume_zscore_20"), 0.0)
        funding = _finite(tkr.get("funding_rate"), 0.0)
        oi = max(0.0, _finite(tkr.get("open_interest"), 0.0))
        bid = _finite(tkr.get("best_bid"), curr_px)
        ask = _finite(tkr.get("best_ask"), curr_px)
        spread_bps = max(0.0, (ask - bid) / max(curr_px, 1e-8) * 10_000.0)

        pools = self._extract_liquidity_pools(df_feat, curr_px, atr)
        nearest_pool = min(pools, key=lambda p: abs(float(p["price"]) - curr_px))
        magnet_px = float(nearest_pool["price"])

        sh20 = float(pools[0]["price"])
        sl20 = float(pools[1]["price"])

        # Cohort initial convictions
        ema_dir = 1.0 if ema21 > ema50 else (-1.0 if ema21 < ema50 else 0.0)
        mom_strength = max(0.0, (adx - 20.0) / 15.0) if adx > 22.0 else 0.15
        oi_mult = 1.25 if oi > 0 else 1.0
        spread_damp = max(0.5, 1.0 - min(0.45, spread_bps / 25.0))

        # Delta Exchange India reports funding_rate in % points (e.g. 0.01 = 0.01%, > +0.03 / < -0.03 = extreme)
        crowd_extreme = abs(funding) >= 0.03
        # Positive extreme funding => longs overcrowded => vulnerable to downward liquidation
        crowd_cascade_bias = -np.sign(funding) * min(2.2, abs(funding) / 0.03) if crowd_extreme else 0.0

        flows: Dict[str, float] = {
            COHORT_MOMENTUM: 0.0,
            COHORT_MM: 0.0,
            COHORT_STOPHUNT: 0.0,
            COHORT_RETAIL: 0.0,
            COHORT_ARB: 0.0,
        }

        micro_px = curr_px
        step_scale = atr * 0.06 * spread_damp
        swept_high = False
        swept_low = False

        for step in range(self.n_steps):
            # 1. Momentum Trend Followers: press direction when ADX > 22 or breakout continues
            drift_from_start = (micro_px - curr_px) / max(atr, 1e-8)
            if adx > 22.0 or abs(drift_from_start) > 0.35:
                mom_impulse = (ema_dir * mom_strength + 0.35 * np.tanh(drift_from_start)) * (1.0 + max(0.0, vol_z) * 0.15)
            else:
                mom_impulse = ema_dir * 0.08

            # 2. Mean-Reversion Market Makers: fade |Ret Z| > 2.0 or sharp micro deviation
            eff_z = ret_z + drift_from_start * 1.15
            if abs(ret_z) > 2.0 or abs(eff_z) > 2.0:
                mm_impulse = -np.sign(eff_z) * min(1.8, (abs(eff_z) - 1.2) * 0.75)
            else:
                mm_impulse = -0.25 * np.tanh(drift_from_start)

            # 3. Stop-Hunt Liquidity Providers: pull toward nearest liquidity magnet, then reverse after sweep
            dist_to_magnet = magnet_px - micro_px
            if micro_px >= sh20 and not swept_high:
                swept_high = True
            if micro_px <= sl20 and not swept_low:
                swept_low = True

            if not swept_high and not swept_low:
                hunt_dir = np.sign(dist_to_magnet) if abs(dist_to_magnet) > 1e-8 else ema_dir
                proximity = max(0.25, 1.4 - min(1.15, abs(dist_to_magnet) / max(atr * 2.5, 1e-8)))
                stop_hunt_impulse = hunt_dir * proximity * 0.95
            else:
                # Reversal bounce after sweeping clustered stops
                stop_hunt_impulse = (-0.9 if swept_high else 0.9) * np.exp(-0.08 * step)

            # 4. High-Leverage Retail Crowd: chases short-term impulse unless funding cascade unwinds them
            if crowd_extreme:
                trigger = 1.0 if ((funding > 0 and drift_from_start < -0.1) or (funding < 0 and drift_from_start > 0.1) or step >= 4) else 0.35
                retail_impulse = float(crowd_cascade_bias) * oi_mult * trigger
            else:
                retail_impulse = 0.25 * ema_dir + 0.20 * np.tanh(drift_from_start)

            # 5. Funding-Rate Arbitrageurs: lean against extreme funding / spot-perp basis
            if crowd_extreme:
                arb_impulse = float(-np.sign(funding) * min(1.6, abs(funding) / 0.03) * 0.75)
            else:
                spot_px = _finite(tkr.get("spot_price"), curr_px)
                basis_ratio = (curr_px - spot_px) / max(curr_px, 1e-8)
                arb_impulse = float(-np.clip(basis_ratio * 250.0, -0.5, 0.5))

            flows[COHORT_MOMENTUM] += float(mom_impulse)
            flows[COHORT_MM] += float(mm_impulse)
            flows[COHORT_STOPHUNT] += float(stop_hunt_impulse)
            flows[COHORT_RETAIL] += float(retail_impulse)
            flows[COHORT_ARB] += float(arb_impulse)

            net_step = mom_impulse + mm_impulse + stop_hunt_impulse + retail_impulse + arb_impulse
            micro_px = max(1e-6, micro_px + net_step * step_scale)

        total_net = sum(flows.values())
        # Map cumulative cohort net flow (~ [-55, +55]) smoothly onto [-100, +100]
        squeeze_score = int(round(float(np.clip(np.tanh(total_net / 28.0) * 100.0, -100.0, 100.0))))

        dominant_cohort = max(flows.keys(), key=lambda k: abs(flows[k]))
        rounded_flows = {k: round(v, 2) for k, v in flows.items()}

        if squeeze_score >= 30:
            bias_desc = "bullish short-squeeze pressure"
        elif squeeze_score <= -30:
            bias_desc = "bearish long-liquidation cascade risk"
        else:
            bias_desc = "balanced two-sided liquidity equilibrium"

        funding_note = (
            f"extreme funding ({funding:+.4f}%) amplifying unwind flow"
            if crowd_extreme
            else f"magnet clustered near ${magnet_px:,.2f}"
        )
        swarm_thesis = f"{dominant_cohort} dominate 20 micro-steps with {bias_desc} ({funding_note})."

        return MarketSwarmResult(
            squeeze_score=squeeze_score,
            dominant_cohort=dominant_cohort,
            nearest_liquidity_magnet=round(magnet_px, 4),
            liquidity_pools=pools,
            cohort_flows=rounded_flows,
            swarm_thesis=swarm_thesis,
            steps_simulated=self.n_steps,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
