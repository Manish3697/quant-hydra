"""
Quant Hydra — backtest/evolution_agents.py
==========================================
Phase 2: Dedicated Per-Strategy AI Optimization Agents (`StrategyEvolutionAgent`),
6-Bucket Stop-Loss Root-Cause Diagnosis, Targeted Parameter Mutation Loop, and
Cross-Regime Take-Profit Consistency Scoring.
"""

from __future__ import annotations

import logging
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backtest.quant_math import run_mcpt_and_walk_forward_gate
from core.features import compute_features
from core.storage import load_candles, record_evolution_run_sync, upsert_strategy_promotion_sync
from core.strategies import ALL_STRATEGY_REGISTRY, get_strategy, resolve_strategy_id
from risk.gatekeeper import evaluate_trend_is_our_friend

logger = logging.getLogger(__name__)

EVOLUTION_STRATEGY_IDS: List[str] = [
    "rp_strategy",
    "brad_goh_structure",
    "session_orb",
]

SL_FAILURE_BUCKETS_6: Tuple[str, ...] = (
    "WRONG_REGIME_FOR_STRATEGY",
    "PREMATURE_ENTRY_NO_DISPLACEMENT",
    "POOR_TIMEFRAME_ALIGNMENT",
    "WEAK_LIQUIDITY_SWEEP_CASCADE",
    "ADVERSE_LIQUIDATION_TIMING",
    "ADVERSE_SESSION_TIMING",
)

REGIMES_3: Tuple[str, ...] = ("TRENDING_BULL", "TRENDING_BEAR", "RANGING_CHOP")

_TREND_BREAKOUT_STRATS = {"session-orb"}


@dataclass
class ParameterSearchSpace:
    strategy_id: str
    min_rr: Tuple[float, float] = (1.8, 3.5)
    displacement_atr_mult: Tuple[float, float] = (1.1, 2.5)
    swing_lookback: Tuple[int, int] = (10, 30)
    liq_flush_z_min: Tuple[float, float] = (0.0, 2.8)
    liq_cluster_buffer_atr: Tuple[float, float] = (0.4, 2.2)
    adx_min: Tuple[float, float] = (12.0, 26.0)
    adx_max: Tuple[float, float] = (28.0, 60.0)
    sl_atr_pad: Tuple[float, float] = (1.0, 2.4)
    counter_trend_risk_pct: Tuple[float, float] = (0.10, 0.25)
    session_masks: Tuple[str, ...] = ("ALL", "ACTIVE_ONLY", "LONDON_NY")
    strict_trend_choices: Tuple[bool, ...] = (False, True)


def build_search_space(strategy_id: str) -> ParameterSearchSpace:
    """Return domain-tailored parameter search bounds for each surviving strategy agent."""
    canon = resolve_strategy_id(strategy_id)
    if canon == "session-orb":
        return ParameterSearchSpace(
            strategy_id=strategy_id,
            min_rr=(2.0, 3.6),
            adx_min=(16.0, 28.0),
            adx_max=(36.0, 65.0),
            session_masks=("LONDON_NY", "ACTIVE_ONLY", "ALL"),
        )
    if canon == "brad-goh-market-structure":
        return ParameterSearchSpace(
            strategy_id=strategy_id,
            min_rr=(2.0, 3.8),
            displacement_atr_mult=(1.2, 2.5),
            sl_atr_pad=(1.2, 2.4),
        )
    return ParameterSearchSpace(strategy_id=strategy_id)


def _halton_val(index: int, base: int) -> float:
    """Deterministic low-discrepancy Halton sequence coordinate in [0, 1)."""
    f = 1.0
    r = 0.0
    i = index + 1
    while i > 0:
        f /= base
        r += f * (i % base)
        i //= base
    return r


def sample_lhs_sobol(space: ParameterSearchSpace, n_samples: int, seed: int = 42) -> List[Dict[str, Any]]:
    """
    Generate `n_samples` stratified Latin-Hypercube + Halton low-discrepancy
    parameter configurations across 11 tuning dimensions.
    """
    n = max(1, int(n_samples))
    rng = np.random.default_rng(seed)

    # Stratified Latin-Hypercube permutations across continuous dims blended with Halton offset
    primes = (2, 3, 5, 7, 11, 13, 17, 19, 23)
    cont_dims = [
        ("min_rr", space.min_rr),
        ("displacement_atr_mult", space.displacement_atr_mult),
        ("swing_lookback", space.swing_lookback),
        ("liq_flush_z_min", space.liq_flush_z_min),
        ("liq_cluster_buffer_atr", space.liq_cluster_buffer_atr),
        ("adx_min", space.adx_min),
        ("adx_max", space.adx_max),
        ("sl_atr_pad", space.sl_atr_pad),
        ("counter_trend_risk_pct", space.counter_trend_risk_pct),
    ]
    lhs_cols: Dict[str, np.ndarray] = {}
    for d_idx, (name, _) in enumerate(cont_dims):
        perm = rng.permutation(n)
        u_halton = np.array([_halton_val(i, primes[d_idx]) for i in range(n)], dtype=float)
        lhs_cols[name] = (perm + u_halton) / float(n)

    configs: List[Dict[str, Any]] = []
    for i in range(n):
        adx_lo = float(round(space.adx_min[0] + lhs_cols["adx_min"][i] * (space.adx_min[1] - space.adx_min[0]), 1))
        adx_hi_raw = float(round(space.adx_max[0] + lhs_cols["adx_max"][i] * (space.adx_max[1] - space.adx_max[0]), 1))
        adx_hi = max(adx_lo + 8.0, adx_hi_raw)
        swing_lb = int(round(space.swing_lookback[0] + lhs_cols["swing_lookback"][i] * (space.swing_lookback[1] - space.swing_lookback[0])))
        configs.append({
            "min_rr": float(round(space.min_rr[0] + lhs_cols["min_rr"][i] * (space.min_rr[1] - space.min_rr[0]), 2)),
            "displacement_atr_mult": float(round(space.displacement_atr_mult[0] + lhs_cols["displacement_atr_mult"][i] * (space.displacement_atr_mult[1] - space.displacement_atr_mult[0]), 2)),
            "swing_lookback": swing_lb,
            "liq_flush_z_min": float(round(space.liq_flush_z_min[0] + lhs_cols["liq_flush_z_min"][i] * (space.liq_flush_z_min[1] - space.liq_flush_z_min[0]), 2)),
            "liq_cluster_buffer_atr": float(round(space.liq_cluster_buffer_atr[0] + lhs_cols["liq_cluster_buffer_atr"][i] * (space.liq_cluster_buffer_atr[1] - space.liq_cluster_buffer_atr[0]), 2)),
            "adx_min": adx_lo,
            "adx_max": adx_hi,
            "sl_atr_pad": float(round(space.sl_atr_pad[0] + lhs_cols["sl_atr_pad"][i] * (space.sl_atr_pad[1] - space.sl_atr_pad[0]), 2)),
            "counter_trend_risk_pct": float(round(space.counter_trend_risk_pct[0] + lhs_cols["counter_trend_risk_pct"][i] * (space.counter_trend_risk_pct[1] - space.counter_trend_risk_pct[0]), 2)),
            "session_mask": str(space.session_masks[i % len(space.session_masks)]),
            "strict_trend_only": bool(space.strict_trend_choices[i % len(space.strict_trend_choices)]),
        })
    return configs


def classify_sl_failure_v2(
    trade: Dict[str, Any],
    df_feat: pd.DataFrame,
    strategy_id: str = "rp-strategy",
) -> str:
    """
    Classify a Stop-Loss exit into 6 deterministic diagnostic buckets:
      1. WRONG_REGIME_FOR_STRATEGY
      2. PREMATURE_ENTRY_NO_DISPLACEMENT
      3. POOR_TIMEFRAME_ALIGNMENT
      4. WEAK_LIQUIDITY_SWEEP_CASCADE
      5. ADVERSE_LIQUIDATION_TIMING
      6. ADVERSE_SESSION_TIMING
    """
    if df_feat.empty:
        return "WRONG_REGIME_FOR_STRATEGY"

    entry_ts = int(trade.get("entry_time") or 0)
    idx = int(df_feat.index.get_indexer([entry_ts], method="nearest")[0])
    row = df_feat.iloc[max(0, idx)]
    side = str(trade.get("side") or "LONG").upper()
    canon = resolve_strategy_id(strategy_id)

    adx = float(row.get("adx_14") or 18.0)
    m_reg = str(row.get("market_regime") or "RANGING_CHOP")
    if canon in _TREND_BREAKOUT_STRATS and (m_reg == "RANGING_CHOP" or adx < 18.0):
        return "WRONG_REGIME_FOR_STRATEGY"
    if canon not in _TREND_BREAKOUT_STRATS and adx > 30.0:
        return "WRONG_REGIME_FOR_STRATEGY"

    opp = "BEARISH" if side == "LONG" else "BULLISH"
    d_bias = str(row.get("daily_bias") or "NEUTRAL").upper()
    h_bias = str(row.get("h1_bias") or "NEUTRAL").upper()
    if d_bias == opp or h_bias == opp:
        return "POOR_TIMEFRAME_ALIGNMENT"

    if side == "LONG":
        dist_liq = float(row.get("dist_to_long_liq_atr") if pd.notna(row.get("dist_to_long_liq_atr")) else 2.0)
        flush_ok = bool(row.get("post_liq_flush_bull", False))
        if dist_liq < 1.2 and not flush_ok:
            return "ADVERSE_LIQUIDATION_TIMING"
    else:
        dist_liq = float(row.get("dist_to_short_liq_atr") if pd.notna(row.get("dist_to_short_liq_atr")) else 2.0)
        flush_ok = bool(row.get("post_liq_flush_bear", False))
        if dist_liq < 1.2 and not flush_ok:
            return "ADVERSE_LIQUIDATION_TIMING"

    entry_px = float(trade.get("entry_price") or row.get("close") or 0.0)
    atr = float(row.get("atr_14") or 0.0)
    if atr > 0 and entry_px > 0:
        if side == "LONG":
            ext_hi = row.get("external_high")
            if ext_hi is not None and pd.notna(ext_hi) and float(ext_hi) > entry_px and (float(ext_hi) - entry_px) < 1.5 * atr:
                return "WEAK_LIQUIDITY_SWEEP_CASCADE"
            if not bool(row.get("bull_sweep", False)) and not bool(row.get("internal_sweep_bull", False)):
                # Check if weak sweep cascade or missing displacement
                pass
        else:
            ext_lo = row.get("external_low")
            if ext_lo is not None and pd.notna(ext_lo) and 0 < float(ext_lo) < entry_px and (entry_px - float(ext_lo)) < 1.5 * atr:
                return "WEAK_LIQUIDITY_SWEEP_CASCADE"

    sess = str(row.get("session") or trade.get("session") or "OFF_PEAK")
    sweep_state = str(row.get("london_sweep_state") or "UNSWEPT")
    if sess == "OFF_PEAK" or (sess == "ASIA" and sweep_state == "UNSWEPT"):
        return "ADVERSE_SESSION_TIMING"

    has_disp = bool(row.get("bull_displacement", False)) if side == "LONG" else bool(row.get("bear_displacement", False))
    has_fvg = bool(row.get("bull_fvg", False)) if side == "LONG" else bool(row.get("bear_fvg", False))
    if not (has_disp or has_fvg):
        return "PREMATURE_ENTRY_NO_DISPLACEMENT"

    return "WEAK_LIQUIDITY_SWEEP_CASCADE"


def mutate_from_sl_diagnosis(
    parent: Dict[str, Any],
    dominant_cause: str,
    space: ParameterSearchSpace,
    rng: np.random.Generator,
) -> Dict[str, Any]:
    """
    Apply targeted mutation driven by the highest-frequency SL failure bucket,
    plus gentle local exploration around surviving elite parameters.
    """
    child = dict(parent)

    if dominant_cause == "POOR_TIMEFRAME_ALIGNMENT":
        child["strict_trend_only"] = True
        child["counter_trend_risk_pct"] = min(float(child.get("counter_trend_risk_pct", 0.25)), 0.25)
        child["min_rr"] = round(min(space.min_rr[1], max(float(child.get("min_rr", 2.0)), 2.5)), 2)
    elif dominant_cause == "ADVERSE_LIQUIDATION_TIMING":
        child["liq_flush_z_min"] = round(min(space.liq_flush_z_min[1], max(1.5, float(child.get("liq_flush_z_min", 1.0)) + 0.5)), 2)
        child["liq_cluster_buffer_atr"] = round(min(space.liq_cluster_buffer_atr[1], max(1.0, float(child.get("liq_cluster_buffer_atr", 0.8)) + 0.45)), 2)
    elif dominant_cause == "WEAK_LIQUIDITY_SWEEP_CASCADE":
        child["sl_atr_pad"] = round(min(space.sl_atr_pad[1], float(child.get("sl_atr_pad", 1.4)) + 0.25), 2)
        child["swing_lookback"] = int(min(space.swing_lookback[1], int(child.get("swing_lookback", 15)) + 4))
    elif dominant_cause == "WRONG_REGIME_FOR_STRATEGY":
        canon = resolve_strategy_id(space.strategy_id)
        if canon in _TREND_BREAKOUT_STRATS:
            child["adx_min"] = round(min(space.adx_min[1], max(20.0, float(child.get("adx_min", 18.0)) + 2.5)), 1)
        else:
            child["adx_max"] = round(max(space.adx_min[0] + 8.0, min(28.0, float(child.get("adx_max", 40.0)) - 4.0)), 1)
    elif dominant_cause == "ADVERSE_SESSION_TIMING":
        child["session_mask"] = "LONDON_NY"
    elif dominant_cause == "PREMATURE_ENTRY_NO_DISPLACEMENT":
        child["displacement_atr_mult"] = round(min(space.displacement_atr_mult[1], float(child.get("displacement_atr_mult", 1.4)) + 0.25), 2)

    # Small controlled local jitter on 2 secondary dims
    child["min_rr"] = round(float(np.clip(float(child["min_rr"]) + rng.normal(0.0, 0.15), space.min_rr[0], space.min_rr[1])), 2)
    child["sl_atr_pad"] = round(float(np.clip(float(child["sl_atr_pad"]) + rng.normal(0.0, 0.12), space.sl_atr_pad[0], space.sl_atr_pad[1])), 2)
    child["adx_max"] = max(float(child["adx_min"]) + 6.0, float(child["adx_max"]))
    return child


class _FastEvolutionCache:
    """Pre-indexed NumPy view of OHLCV + features + cached candidate pools for rapid 250–2,000+ loops."""

    def __init__(self, symbol: str, strategy_id: str, df_closed: pd.DataFrame, df_feat: pd.DataFrame) -> None:
        self.symbol = symbol.upper()
        self.strategy_id = resolve_strategy_id(strategy_id)
        self.n = len(df_feat)
        self.ts = df_feat.index.to_numpy(dtype=np.int64)
        self.ts_to_idx = {int(t): i for i, t in enumerate(self.ts)}
        self.open = df_closed["open"].to_numpy(dtype=float)
        self.high = df_closed["high"].to_numpy(dtype=float)
        self.low = df_closed["low"].to_numpy(dtype=float)
        self.close = df_closed["close"].to_numpy(dtype=float)
        self.atr = df_feat["atr_14"].fillna(df_closed["close"] * 0.005).to_numpy(dtype=float)
        self.adx = df_feat["adx_14"].fillna(18.0).to_numpy(dtype=float)
        self.sess = df_feat["session"].astype(str).to_numpy()
        self.sweep_state = df_feat["london_sweep_state"].astype(str).to_numpy() if "london_sweep_state" in df_feat.columns else np.full(self.n, "UNSWEPT", dtype=object)
        self.d_bias = df_feat["daily_bias"].astype(str).to_numpy() if "daily_bias" in df_feat.columns else np.full(self.n, "NEUTRAL", dtype=object)
        self.h_bias = df_feat["h1_bias"].astype(str).to_numpy() if "h1_bias" in df_feat.columns else np.full(self.n, "NEUTRAL", dtype=object)
        self.m_bias = df_feat["m15_bias"].astype(str).to_numpy() if "m15_bias" in df_feat.columns else np.full(self.n, "NEUTRAL", dtype=object)
        self.m_reg = df_feat["market_regime"].astype(str).to_numpy() if "market_regime" in df_feat.columns else np.full(self.n, "RANGING_CHOP", dtype=object)
        self.bull_disp = df_feat["bull_displacement"].to_numpy(dtype=bool) if "bull_displacement" in df_feat.columns else np.zeros(self.n, dtype=bool)
        self.bear_disp = df_feat["bear_displacement"].to_numpy(dtype=bool) if "bear_displacement" in df_feat.columns else np.zeros(self.n, dtype=bool)
        self.bull_fvg = df_feat["bull_fvg"].to_numpy(dtype=bool)
        self.bear_fvg = df_feat["bear_fvg"].to_numpy(dtype=bool)
        self.bull_sweep = df_feat["bull_sweep"].to_numpy(dtype=bool)
        self.bear_sweep = df_feat["bear_sweep"].to_numpy(dtype=bool)
        self.int_bull = df_feat["internal_sweep_bull"].to_numpy(dtype=bool) if "internal_sweep_bull" in df_feat.columns else np.zeros(self.n, dtype=bool)
        self.int_bear = df_feat["internal_sweep_bear"].to_numpy(dtype=bool) if "internal_sweep_bear" in df_feat.columns else np.zeros(self.n, dtype=bool)
        self.liq_z = df_feat["liq_spike_z"].fillna(0.0).to_numpy(dtype=float) if "liq_spike_z" in df_feat.columns else np.zeros(self.n)
        self.dist_s_liq = df_feat["dist_to_short_liq_atr"].fillna(1.5).to_numpy(dtype=float) if "dist_to_short_liq_atr" in df_feat.columns else np.full(self.n, 1.5)
        self.dist_l_liq = df_feat["dist_to_long_liq_atr"].fillna(1.5).to_numpy(dtype=float) if "dist_to_long_liq_atr" in df_feat.columns else np.full(self.n, 1.5)
        self.flush_bull = df_feat["post_liq_flush_bull"].to_numpy(dtype=bool) if "post_liq_flush_bull" in df_feat.columns else np.zeros(self.n, dtype=bool)
        self.flush_bear = df_feat["post_liq_flush_bear"].to_numpy(dtype=bool) if "post_liq_flush_bear" in df_feat.columns else np.zeros(self.n, dtype=bool)
        self.ext_hi = df_feat["external_high"].fillna(df_closed["high"]).to_numpy(dtype=float) if "external_high" in df_feat.columns else self.high
        self.ext_lo = df_feat["external_low"].fillna(df_closed["low"]).to_numpy(dtype=float) if "external_low" in df_feat.columns else self.low

        # Compute 3-bar ATR impulse once for fast displacement_atr_mult checks
        prev_o2 = np.roll(self.open, 2)
        prev_o2[:2] = self.open[:2]
        self.disp_ratio = np.abs(self.close - prev_o2) / np.maximum(self.atr, 1e-6)
        self._sig_cache: Dict[int, List[Tuple[int, str, float, float, float]]] = {}

    def get_base_signals(self, swing_lookback: int) -> List[Tuple[int, str, float, float, float]]:
        bucket = max(5, (int(swing_lookback) // 5) * 5)
        if bucket in self._sig_cache:
            return self._sig_cache[bucket]
        strat = get_strategy(self.strategy_id, swing_lookback=bucket)
        sigs = strat.generate_signals(df_feat=self._df_feat_ref)
        packed: List[Tuple[int, str, float, float, float]] = []
        for s in sigs:
            idx = self.ts_to_idx.get(int(s.timestamp))
            if idx is not None and idx + 1 < self.n:
                packed.append((idx, str(s.side), float(s.entry_price), float(s.stop_loss), float(s.alpha_score)))
        self._sig_cache[bucket] = packed
        return packed


@dataclass
class StrategyEvolutionAgent:
    """
    Dedicated per-strategy evolutionary optimizer running Latin-Hypercube / Halton
    sampling + SL-Diagnostic targeted mutations + Cross-Regime TP Consistency & MCPT gate.
    """

    strategy_id: str
    symbol: str = "ETHUSD"
    seed: int = 42
    space: ParameterSearchSpace = field(init=False)

    def __post_init__(self) -> None:
        self.canon_id = resolve_strategy_id(self.strategy_id)
        self.space = build_search_space(self.strategy_id)
        self.symbol = self.symbol.upper()

    def _evaluate_variant(
        self,
        params: Dict[str, Any],
        cache: _FastEvolutionCache,
        df_feat: pd.DataFrame,
    ) -> Dict[str, Any]:
        sigs = cache.get_base_signals(int(params["swing_lookback"]))
        adx_min = float(params["adx_min"])
        adx_max = float(params["adx_max"])
        sess_mask = str(params["session_mask"])
        disp_req = float(params["displacement_atr_mult"])
        liq_z_min = float(params["liq_flush_z_min"])
        liq_buf = float(params["liq_cluster_buffer_atr"])
        min_rr = float(params["min_rr"])
        sl_pad = float(params["sl_atr_pad"])
        strict_trend = bool(params["strict_trend_only"])
        ct_risk = float(params["counter_trend_risk_pct"])

        wins_sum = 0.0
        losses_sum = 0.0
        net_r_sum = 0.0
        n_trades = 0
        tp_hits = 0
        regime_wins: Dict[str, float] = {r: 0.0 for r in REGIMES_3}
        regime_losses: Dict[str, float] = {r: 0.0 for r in REGIMES_3}
        regime_trades: Dict[str, int] = {r: 0 for r in REGIMES_3}
        regime_tp: Dict[str, int] = {r: 0 for r in REGIMES_3}
        sl_counts: Dict[str, int] = {b: 0 for b in SL_FAILURE_BUCKETS_6}
        ct_tracker: Dict[str, int] = {}
        last_exit_idx = -1

        for idx, side, entry_px, base_sl, alpha_sc in sigs:
            if idx <= last_exit_idx:
                continue
            cur_adx = float(cache.adx[idx])
            if cur_adx < adx_min or cur_adx > adx_max:
                continue

            cur_sess = str(cache.sess[idx])
            if sess_mask == "LONDON_NY" and cur_sess not in ("LONDON", "NY_OVERLAP"):
                continue
            if sess_mask == "ACTIVE_ONLY" and cur_sess == "OFF_PEAK":
                continue

            if float(cache.disp_ratio[idx]) < disp_req and not (cache.bull_fvg[idx] if side == "LONG" else cache.bear_fvg[idx]):
                continue

            # Liquidation buffer & flush check
            if side == "LONG":
                if float(cache.dist_l_liq[idx]) < liq_buf and not bool(cache.flush_bull[idx]) and float(cache.liq_z[idx]) < liq_z_min:
                    continue
            else:
                if float(cache.dist_s_liq[idx]) < liq_buf and not bool(cache.flush_bear[idx]) and float(cache.liq_z[idx]) < liq_z_min:
                    continue

            t_dec = evaluate_trend_is_our_friend(
                symbol=self.symbol,
                side="LONG" if side == "LONG" else "SHORT",
                daily_bias=str(cache.d_bias[idx]),
                h1_bias=str(cache.h_bias[idx]),
                m15_bias=str(cache.m_bias[idx]),
                adx_14=cur_adx,
                rr_ratio=min_rr,
                raw_probability=alpha_sc,
                bar_idx=idx,
                base_risk_pct=1.00,
                strict_trend_only=strict_trend,
                cooldown_tracker=ct_tracker,
                promoted_sizing=True,
            )
            if not t_dec.approved:
                continue

            risk_weight = min(t_dec.allocated_risk_pct, ct_risk) if t_dec.trend_tier == "COUNTER_TREND" else t_dec.allocated_risk_pct

            cur_atr = max(float(cache.atr[idx]), entry_px * 0.002)
            raw_risk = abs(entry_px - base_sl)
            risk_dist = max(0.55 * cur_atr, min(2.8 * cur_atr, raw_risk * (sl_pad / 1.4)))
            if side == "LONG":
                sl = entry_px - risk_dist
                tp = entry_px + min_rr * risk_dist
            else:
                sl = entry_px + risk_dist
                tp = entry_px - min_rr * risk_dist
            if sl <= 0 or tp <= 0:
                continue

            # Causal forward barrier scan
            r_out = 0.0
            hit_tp = False
            hit_sl = False
            max_j = min(cache.n, idx + 72)
            exit_j = max_j - 1
            for j in range(idx + 1, max_j):
                if side == "LONG":
                    if cache.low[j] <= sl:
                        r_out = -1.0
                        hit_sl = True
                        exit_j = j
                        break
                    if cache.high[j] >= tp:
                        r_out = min_rr
                        hit_tp = True
                        exit_j = j
                        break
                else:
                    if cache.high[j] >= sl:
                        r_out = -1.0
                        hit_sl = True
                        exit_j = j
                        break
                    if cache.low[j] <= tp:
                        r_out = min_rr
                        hit_tp = True
                        exit_j = j
                        break
            else:
                exit_px = float(cache.close[exit_j])
                r_out = ((exit_px - entry_px) if side == "LONG" else (entry_px - exit_px)) / max(risk_dist, 1e-9)

            last_exit_idx = exit_j
            net_r = (r_out - 0.08) * risk_weight
            net_r_sum += net_r
            reg = str(cache.m_reg[idx])
            if reg not in regime_trades:
                reg = "RANGING_CHOP"

            n_trades += 1
            regime_trades[reg] += 1
            if hit_tp:
                tp_hits += 1
                regime_tp[reg] += 1

            if net_r >= 0:
                wins_sum += net_r
                regime_wins[reg] += net_r
            else:
                losses_sum += abs(net_r)
                regime_losses[reg] += abs(net_r)
                if hit_sl or net_r < 0:
                    bucket = classify_sl_failure_v2(
                        {"entry_time": int(cache.ts[idx]), "side": side, "entry_price": entry_px, "session": cur_sess},
                        df_feat,
                        self.strategy_id,
                    )
                    sl_counts[bucket] = sl_counts.get(bucket, 0) + 1

        overall_pf = (
            min(99.0, wins_sum / losses_sum)
            if losses_sum > 1e-9
            else (99.0 if wins_sum > 1e-9 else 0.0)
        )
        regime_stats: Dict[str, Dict[str, Any]] = {}
        active_pfs: List[float] = []
        for reg in REGIMES_3:
            tr_c = regime_trades[reg]
            rw = regime_wins[reg]
            rl = regime_losses[reg]
            r_pf = min(99.0, rw / rl) if rl > 1e-9 else (99.0 if rw > 1e-9 else 0.0)
            tp_rate = round((regime_tp[reg] / tr_c) * 100.0, 1) if tr_c > 0 else 0.0
            regime_stats[reg] = {
                "trades": tr_c,
                "tp_hits": regime_tp[reg],
                "tp_hit_rate": tp_rate,
                "profit_factor": round(r_pf, 3),
            }
            if tr_c >= 3:
                active_pfs.append(r_pf)

        worst_active_pf = min(active_pfs) if active_pfs else overall_pf
        total_sl = sum(sl_counts.values())
        dom_sl = max(sl_counts.items(), key=lambda kv: kv[1])[0] if total_sl > 0 else "WRONG_REGIME_FOR_STRATEGY"
        tp_rate_all = (tp_hits / n_trades) * 100.0 if n_trades > 0 else 0.0

        # Multi-objective fitness favoring Cross-Regime TP Consistency + sample sufficiency
        trade_bonus = min(1.0, n_trades / 15.0)
        fitness = trade_bonus * (
            0.55 * min(overall_pf, 4.0)
            + 0.45 * min(worst_active_pf, 3.0)
            + 0.01 * tp_rate_all
        )

        return {
            "params": params,
            "total_trades": n_trades,
            "tp_hits": tp_hits,
            "tp_hit_rate": round(tp_rate_all, 1),
            "overall_pf": round(overall_pf, 3),
            "worst_regime_pf": round(worst_active_pf, 3),
            "net_pnl_usd": round(net_r_sum * 100.0, 2),
            "regime_stats": regime_stats,
            "sl_diagnosis": {
                "total_sl_losses": total_sl,
                "dominant_cause": dom_sl,
                "counts": sl_counts,
            },
            "fitness": round(fitness, 4),
        }

    def run_evolution(
        self,
        df_closed: pd.DataFrame,
        df_feat: pd.DataFrame,
        *,
        n_iterations: int = 250,
        job_id: str = "",
        persist: bool = True,
        n_mcpt_perms: int = 80,
        progress_cb: Optional[Callable[[int, int, float, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        db_path: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Execute multi-generation Latin-Hypercube + SL-Diagnostic mutation search
        across `n_iterations` (typically 250..2,000+), validate finalist via
        Cross-Regime TP Consistency + MCPT/Walk-Forward Gate, and log to SQLite.
        """
        n_total = max(12, int(n_iterations))
        cache = _FastEvolutionCache(self.symbol, self.strategy_id, df_closed, df_feat)
        cache._df_feat_ref = df_feat
        rng = np.random.default_rng(self.seed)

        # Split budget: ~45% LHS/Halton initial generation + ~55% SL-targeted evolution gens
        n_init = max(8, int(n_total * 0.45))
        initial_pop = sample_lhs_sobol(self.space, n_init, seed=self.seed)
        baseline_params = dict(initial_pop[0])
        before_eval = self._evaluate_variant(baseline_params, cache, df_feat)

        evaluated: List[Dict[str, Any]] = []
        done = 0
        best_eval = before_eval

        for p in initial_pop:
            if cancel_check and cancel_check():
                break
            ev = self._evaluate_variant(p, cache, df_feat)
            evaluated.append(ev)
            done += 1
            if ev["fitness"] > best_eval["fitness"]:
                best_eval = ev
            if progress_cb and (done % 15 == 0 or done == n_total):
                progress_cb(done, n_total, float(best_eval["overall_pf"]), str(best_eval["sl_diagnosis"]["dominant_cause"]))

        # Evolutionary Generations driven by SL Root-Cause Diagnosis
        n_gens = 3
        remaining = max(0, n_total - done)
        per_gen = max(1, math.ceil(remaining / n_gens)) if remaining > 0 else 0
        for gen in range(1, n_gens + 1):
            if done >= n_total or (cancel_check and cancel_check()):
                break
            evaluated.sort(key=lambda r: (r["fitness"], r["overall_pf"]), reverse=True)
            elites = evaluated[: max(3, min(8, len(evaluated) // 3))]
            count_this_gen = min(per_gen, n_total - done)
            for k in range(count_this_gen):
                if cancel_check and cancel_check():
                    break
                parent = elites[k % len(elites)]
                dom_cause = str(parent["sl_diagnosis"]["dominant_cause"])
                child_p = mutate_from_sl_diagnosis(parent["params"], dom_cause, self.space, rng)
                ev = self._evaluate_variant(child_p, cache, df_feat)
                ev["generation"] = gen
                evaluated.append(ev)
                done += 1
                if ev["fitness"] > best_eval["fitness"]:
                    best_eval = ev
                if progress_cb and (done % 15 == 0 or done == n_total):
                    progress_cb(done, n_total, float(best_eval["overall_pf"]), dom_cause)

        # Final Statistical Promotion Check (Cross-Regime TP Consistency + MCPT/WF Gate)
        gate = run_mcpt_and_walk_forward_gate(
            df_ohlcv=df_closed,
            strategy_id=self.canon_id,
            symbol=self.symbol,
            n_insample_perms=max(12, int(n_mcpt_perms)),
            n_wf_perms=max(10, int(n_mcpt_perms // 2)),
            strict_trend_only=bool(best_eval["params"]["strict_trend_only"]),
        )

        cross_regime_ok = (
            float(best_eval["overall_pf"]) >= 1.35
            and float(best_eval["worst_regime_pf"]) >= 1.05
            and float(best_eval["net_pnl_usd"]) > 0.0
            and int(best_eval["total_trades"]) >= 30
        )
        survival_gate = dict(gate.get("survival_gate") or {})
        promoted = bool(
            cross_regime_ok
            and gate.get("promoted_to_live", False)
            and survival_gate.get("passed", False)
        )
        status = "LIVE_PROMOTED" if promoted else "DROPPED_UNPROFITABLE"
        dom_sl = str(best_eval["sl_diagnosis"]["dominant_cause"])

        verdict = (
            f"LIVE PROMOTED — Cross-Regime PF {best_eval['overall_pf']:.2f} (Worst Regime {best_eval['worst_regime_pf']:.2f}), "
            f"OOS WF PF {gate['oos_walk_forward_pf']:.2f}, IS p={gate['insample_mcpt_p']:.3f}, WF p={gate['walk_forward_mcpt_p']:.3f}."
            if promoted
            else f"DROPPED — PF {best_eval['overall_pf']:.2f} / Worst Regime {best_eval['worst_regime_pf']:.2f} "
            f"({best_eval['total_trades']}T, OOS PF {gate['oos_walk_forward_pf']:.2f}, WF p={gate['walk_forward_mcpt_p']:.3f}); "
            f"dominant SL failure: {dom_sl}."
        )

        result = {
            "job_id": job_id,
            "symbol": self.symbol,
            "strategy_id": self.strategy_id,
            "canonical_strategy_id": self.canon_id,
            "iterations": done,
            "generations": n_gens,
            "status": status,
            "promoted_to_live": promoted,
            "survival_gate": survival_gate,
            "survival_passed": bool(survival_gate.get("passed", False)),
            "before_params": before_eval["params"],
            "before_pf": float(before_eval["overall_pf"]),
            "best_params": best_eval["params"],
            "overall_pf": float(best_eval["overall_pf"]),
            "worst_regime_pf": float(best_eval["worst_regime_pf"]),
            "tp_hit_rate": float(best_eval["tp_hit_rate"]),
            "total_trades": int(best_eval["total_trades"]),
            "regime_stats": best_eval["regime_stats"],
            "sl_diagnosis": best_eval["sl_diagnosis"],
            "dominant_sl_cause": dom_sl,
            "in_sample_pf": float(gate.get("in_sample_pf", 0.0)),
            "oos_walk_forward_pf": float(gate.get("oos_walk_forward_pf", 0.0)),
            "insample_mcpt_p": float(gate.get("insample_mcpt_p", 1.0)),
            "walk_forward_mcpt_p": float(gate.get("walk_forward_mcpt_p", 1.0)),
            "verdict": verdict,
        }

        if persist:
            import json as _json
            record_evolution_run_sync(
                job_id=job_id,
                symbol=self.symbol,
                strategy_id=self.canon_id,
                generation=n_gens,
                iterations=done,
                status=status,
                best_params=best_eval["params"],
                before_params=before_eval["params"],
                overall_pf=float(best_eval["overall_pf"]),
                worst_regime_pf=float(best_eval["worst_regime_pf"]),
                regime_stats=best_eval["regime_stats"],
                sl_diagnosis=best_eval["sl_diagnosis"],
                dominant_sl_cause=dom_sl,
                insample_mcpt_p=float(gate.get("insample_mcpt_p", 1.0)),
                walk_forward_mcpt_p=float(gate.get("walk_forward_mcpt_p", 1.0)),
                oos_walk_forward_pf=float(gate.get("oos_walk_forward_pf", 0.0)),
                promoted_to_live=promoted,
                verdict=verdict,
                db_path=db_path,
            )
            upsert_strategy_promotion_sync(
                symbol=self.symbol,
                strategy_id=self.canon_id,
                promoted_to_live=promoted,
                in_sample_pf=float(gate.get("in_sample_pf", 0.0)),
                oos_walk_forward_pf=float(gate.get("oos_walk_forward_pf", 0.0)),
                insample_mcpt_p=float(gate.get("insample_mcpt_p", 1.0)),
                walk_forward_mcpt_p=float(gate.get("walk_forward_mcpt_p", 1.0)),
                in_sample_trades=int(gate.get("in_sample_trades", 0)),
                oos_trades=int(gate.get("oos_trades", 0)),
                sl_diagnostics_json=_json.dumps(best_eval["sl_diagnosis"]),
                db_path=db_path,
            )

        return result


def run_evolution_sweep(
    *,
    symbols: Optional[Sequence[str]] = None,
    strategy_ids: Optional[Sequence[str]] = None,
    resolution: str = "15m",
    iterations_per_pair: int = 250,
    n_mcpt_perms: int = 60,
    job_id: str = "",
    persist: bool = True,
    progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Execute dedicated `StrategyEvolutionAgent` evolution across all target assets
    and strategy IDs, returning the consolidated leaderboard + SL diagnosis summary.
    """
    target_syms = [
        str(s).upper() for s in (symbols or ["ETHUSD", "BTCUSD", "XAUTUSD", "SOLUSD", "ZECUSD", "XRPUSD"])
    ]
    target_strats = list(strategy_ids or EVOLUTION_STRATEGY_IDS)
    total_pairs = max(1, len(target_syms) * len(target_strats))
    total_iters = total_pairs * max(12, int(iterations_per_pair))

    leaderboard: List[Dict[str, Any]] = []
    agg_sl: Dict[str, int] = {b: 0 for b in SL_FAILURE_BUCKETS_6}
    best_pf_so_far = 0.0
    completed_iters = 0

    pair_idx = 0
    for sym in target_syms:
        if cancel_check and cancel_check():
            break
        df_base = load_candles(sym, resolution, prefer_enriched=True)
        if df_base.empty or len(df_base) < 160:
            for sid in target_strats:
                pair_idx += 1
                leaderboard.append({
                    "symbol": sym,
                    "strategy_id": sid,
                    "canonical_strategy_id": resolve_strategy_id(sid),
                    "iterations": 0,
                    "status": "DROPPED_UNPROFITABLE",
                    "promoted_to_live": False,
                    "overall_pf": 0.0,
                    "worst_regime_pf": 0.0,
                    "tp_hit_rate": 0.0,
                    "total_trades": 0,
                    "dominant_sl_cause": "WRONG_REGIME_FOR_STRATEGY",
                    "verdict": f"Insufficient {resolution} Parquet candles for {sym}.",
                })
            continue

        df_1h = load_candles(sym, "1h")
        df_1d = load_candles(sym, "1d")
        # Drop last candle only if unclosed, and cap sweep window for O(1) speed regardless of archive growth
        from backtest.engine import drop_unclosed_last_candle
        df_closed, _ = drop_unclosed_last_candle(df_base, resolution=resolution)
        max_sweep_bars = 1000 if int(iterations_per_pair) <= 30 else 3000
        if len(df_closed) > max_sweep_bars:
            df_closed = df_closed.iloc[-max_sweep_bars:]
        df_feat = compute_features(
            df_closed,
            df_1h=df_1h if not df_1h.empty else None,
            df_1d=df_1d if not df_1d.empty else None,
        )

        for sid in target_strats:
            if cancel_check and cancel_check():
                break
            pair_base_done = pair_idx * int(iterations_per_pair)

            def _pair_progress(done_i: int, pair_tot: int, cur_pf: float, dom_cause: str) -> None:
                nonlocal best_pf_so_far, completed_iters
                best_pf_so_far = max(best_pf_so_far, float(cur_pf))
                completed_iters = pair_base_done + int(done_i)
                if progress_cb:
                    progress_cb({
                        "completed_iterations": completed_iters,
                        "total_iterations": total_iters,
                        "current_symbol": sym,
                        "current_strategy": sid,
                        "best_pf_so_far": round(best_pf_so_far, 3),
                        "sl_diagnosis_summary": {"counts": dict(agg_sl), "latest_dominant": dom_cause},
                    })

            agent = StrategyEvolutionAgent(strategy_id=sid, symbol=sym)
            res = agent.run_evolution(
                df_closed,
                df_feat,
                n_iterations=int(iterations_per_pair),
                job_id=job_id,
                persist=persist,
                n_mcpt_perms=n_mcpt_perms,
                progress_cb=_pair_progress,
                cancel_check=cancel_check,
                db_path=db_path,
            )
            leaderboard.append(res)
            best_pf_so_far = max(best_pf_so_far, float(res.get("overall_pf", 0.0)))
            for b, cnt in (res.get("sl_diagnosis", {}).get("counts") or {}).items():
                agg_sl[b] = agg_sl.get(b, 0) + int(cnt)
            pair_idx += 1

    leaderboard.sort(
        key=lambda r: (
            0 if r.get("promoted_to_live") else 1,
            -float(r.get("overall_pf", 0.0)),
            -float(r.get("worst_regime_pf", 0.0)),
        )
    )
    total_sl = sum(agg_sl.values())
    dom_global = max(agg_sl.items(), key=lambda kv: kv[1])[0] if total_sl > 0 else "WRONG_REGIME_FOR_STRATEGY"

    return {
        "job_id": job_id,
        "symbols": target_syms,
        "strategies": target_strats,
        "resolution": resolution,
        "iterations_per_pair": int(iterations_per_pair),
        "total_iterations": completed_iters or total_iters,
        "promoted_count": sum(1 for r in leaderboard if r.get("promoted_to_live")),
        "dropped_count": sum(1 for r in leaderboard if not r.get("promoted_to_live")),
        "sl_diagnosis_summary": {
            "total_sl_losses": total_sl,
            "dominant_cause": dom_global,
            "counts": agg_sl,
            "breakdown": [
                {
                    "category": b,
                    "count": agg_sl[b],
                    "pct": round((agg_sl[b] / total_sl) * 100.0, 1) if total_sl > 0 else 0.0,
                }
                for b in SL_FAILURE_BUCKETS_6
            ],
        },
        "leaderboard": leaderboard,
    }
