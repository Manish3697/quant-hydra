"""
Quant Hydra — backtest/quant_math.py
=====================================
Phase 3/4 Institutional Quantitative Validation Engine:
    • Sortino Ratio (downside-deviation-only annualized risk-adjusted return)
    • Calmar Ratio (annualized return / max drawdown %)
    • 18% GST on Indian Exchange Trading Fees
    • Walk-Forward Validation (70% In-Sample Train vs. 30% Out-of-Sample Test)
    • 1,000-Run Monte Carlo Resampling Simulator (Median Equity, P95 Drawdown, Risk of Ruin)
    • Plain-English 1-line interpretations for every institutional metric
"""

from __future__ import annotations

import math
from dataclasses import asdict, is_dataclass
from datetime import datetime
from typing import Any, Dict, List

import numpy as np
import pandas as pd


def sanitize_for_json(obj: Any) -> Any:
    """
    Comprehensive recursive JSON sanitizer.
    Converts any float NaN/Inf, numpy scalar/generic/bool/array, pd.Timestamp,
    pd.NA/NaT, or dataclass into native JSON-serializable finite Python types.
    """
    if obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return 0.0 if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [sanitize_for_json(v) for v in obj]
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        v = float(obj)
        return 0.0 if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(obj, np.ndarray):
        return sanitize_for_json(obj.tolist())
    if isinstance(obj, np.generic):
        return sanitize_for_json(obj.item())
    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    if is_dataclass(obj) and not isinstance(obj, type):
        return sanitize_for_json(asdict(obj))
    return obj


def _safe_finite(val: Any, fallback: float = 0.0) -> float:
    try:
        f = float(val)
        return f if np.isfinite(f) else fallback
    except (TypeError, ValueError):
        return fallback


def compute_sortino_ratio(equity_values: np.ndarray, bars_per_year: float) -> float:
    """Annualized Sortino ratio using downside deviation below 0% per bar (NaN/Inf safe)."""
    if len(equity_values) < 3 or bars_per_year <= 0 or not np.isfinite(bars_per_year):
        return 0.0
    eq = np.asarray(equity_values, dtype=float)
    denom = np.where(np.isfinite(eq[:-1]) & (eq[:-1] > 0), eq[:-1], 1.0)
    rets = np.diff(eq) / denom
    rets = rets[np.isfinite(rets)]
    if rets.size == 0:
        return 0.0
    downside = rets[rets < 0]
    if len(downside) == 0:
        return 99.99 if float(np.mean(rets)) > 0 else 0.0
    downside_dev = float(np.sqrt(np.mean(np.square(downside))))
    if not np.isfinite(downside_dev) or downside_dev <= 1e-12:
        return 0.0
    return _safe_finite((float(np.mean(rets)) / downside_dev) * float(np.sqrt(bars_per_year)))


def compute_calmar_ratio(net_pnl_pct: float, max_drawdown_pct: float, span_seconds: float) -> float:
    """Annualized return divided by max drawdown % (NaN/Inf safe)."""
    if not (np.isfinite(net_pnl_pct) and np.isfinite(max_drawdown_pct) and np.isfinite(span_seconds)):
        return 0.0
    if max_drawdown_pct <= 1e-9:
        return 99.99 if net_pnl_pct > 0 else 0.0
    years = max(span_seconds / (365.0 * 86400.0), 1.0 / 365.0)
    annual_ret_pct = net_pnl_pct / max(years, 1e-9)
    return _safe_finite(annual_ret_pct / max_drawdown_pct)


def build_metric_interpretations(metrics: Dict[str, Any]) -> Dict[str, str]:
    """Generate crisp 1-line human-friendly explanations for each core quant metric."""
    sortino = _safe_finite(metrics.get("sortino_ratio", 0.0))
    calmar = _safe_finite(metrics.get("calmar_ratio", 0.0))
    pf = _safe_finite(metrics.get("profit_factor", 0.0))
    exp_r = _safe_finite(metrics.get("expectancy_r", 0.0))
    net_gst = _safe_finite(metrics.get("net_pnl_after_gst_usd", metrics.get("net_pnl_usd", 0.0)))

    return {
        "sortino_ratio": (
            f"Sortino {sortino:.2f} — strong downside-protected return"
            if sortino >= 1.5
            else f"Sortino {sortino:.2f} — moderate upside vs. downside volatility"
            if sortino >= 0.5
            else f"Sortino {sortino:.2f} — downside swings outweigh gains"
        ),
        "calmar_ratio": (
            f"Calmar {calmar:.2f} — healthy return relative to max drawdown"
            if calmar >= 2.0
            else f"Calmar {calmar:.2f} — recovery pace vs. worst equity dip"
        ),
        "profit_factor": (
            f"PF {pf:.2f} — institutional grade (>1.30 gross win/loss)"
            if pf >= 1.3
            else f"PF {pf:.2f} — borderline edge (1.00–1.29)"
            if pf >= 1.0
            else f"PF {pf:.2f} — negative expectancy (<1.00)"
        ),
        "expectancy": (
            f"Expectancy {exp_r:+.2f}R per trade — average risk-adjusted edge per setup"
        ),
        "net_after_gst": (
            f"After-tax Net ${net_gst:+.2f} — includes 0.05% taker fee + 18% GST"
        ),
    }


def run_monte_carlo(
    trades: List[Dict[str, Any]],
    initial_capital: float = 10000.0,
    n_runs: int = 1000,
    seed: int = 42,
    ruin_threshold_pct: float = 50.0,
) -> Dict[str, Any]:
    """
    Bootstrap/permute historical trade net PnLs `n_runs` times (default 1,000)
    to quantify sequence risk, 95th-percentile max drawdown, and risk of ruin.
    """
    if not trades:
        return {
            "n_runs": n_runs,
            "median_final_equity": round(initial_capital, 2),
            "p05_final_equity": round(initial_capital, 2),
            "p95_final_equity": round(initial_capital, 2),
            "p95_max_drawdown_pct": 0.0,
            "risk_of_ruin_pct": 0.0,
            "distribution": [],
            "fan_paths": {"p05": [], "p50": [], "p95": []},
            "interpretation": "No closed trades available for Monte Carlo resampling.",
        }

    pnls = np.array([_safe_finite(t.get("net_pnl", 0.0), 0.0) for t in trades], dtype=float)
    n_trades = len(pnls)
    rng = np.random.default_rng(seed)

    # Sample with replacement across n_runs x n_trades
    sampled_idx = rng.integers(0, n_trades, size=(n_runs, n_trades))
    sampled_pnls = pnls[sampled_idx]

    equity_paths = initial_capital + np.cumsum(sampled_pnls, axis=1)
    equity_with_start = np.hstack([np.full((n_runs, 1), initial_capital), equity_paths])

    peaks = np.maximum.accumulate(equity_with_start, axis=1)
    drawdowns = np.where(peaks > 0, ((peaks - equity_with_start) / peaks) * 100.0, 100.0)
    max_dds = np.max(drawdowns, axis=1)

    final_equities = equity_paths[:, -1]
    ruin_floor = initial_capital * (1.0 - ruin_threshold_pct / 100.0)
    ruined_runs = np.any(equity_with_start <= ruin_floor, axis=1)

    median_eq = float(np.median(final_equities))
    p05_eq = float(np.percentile(final_equities, 5))
    p95_eq = float(np.percentile(final_equities, 95))
    p95_dd = float(np.percentile(max_dds, 95))
    ruin_pct = float(np.mean(ruined_runs) * 100.0)

    # 12-bin histogram of final equity
    hist_counts, bin_edges = np.histogram(final_equities, bins=12)
    distribution = [
        {
            "range": f"${bin_edges[i]:.0f}–${bin_edges[i+1]:.0f}",
            "midpoint": round(float((bin_edges[i] + bin_edges[i + 1]) / 2.0), 2),
            "count": int(hist_counts[i]),
        }
        for i in range(len(hist_counts))
    ]

    # Percentile fan curves across trade step
    fan_p05 = [round(float(x), 2) for x in np.percentile(equity_with_start, 5, axis=0)]
    fan_p50 = [round(float(x), 2) for x in np.percentile(equity_with_start, 50, axis=0)]
    fan_p95 = [round(float(x), 2) for x in np.percentile(equity_with_start, 95, axis=0)]

    return sanitize_for_json({
        "n_runs": n_runs,
        "median_final_equity": round(median_eq, 2),
        "p05_final_equity": round(p05_eq, 2),
        "p95_final_equity": round(p95_eq, 2),
        "p95_max_drawdown_pct": round(p95_dd, 2),
        "risk_of_ruin_pct": round(ruin_pct, 2),
        "distribution": distribution,
        "fan_paths": {
            "p05": fan_p05,
            "p50": fan_p50,
            "p95": fan_p95,
        },
        "interpretation": (
            f"{n_runs} simulated sequences: Median ${median_eq:,.2f}, "
            f"95% worst DD -{p95_dd:.2f}%, Risk of Ruin {ruin_pct:.1f}%."
        ),
    })


def evaluate_strategy_survival_gate(
    *,
    profit_factor: float,
    net_pnl_usd: float,
    total_trades: int,
    oos_sharpe: Optional[float] = None,
    is_sharpe: Optional[float] = None,
    mc_p95_max_dd_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Task 1 Quantitative Strategy Survival Gate enforcing:
      • Profit Factor >= 1.35
      • Net P&L > 0
      • Trade Count >= 30
      • OOS/IS Sharpe Decay >= 0.50 (when WF splits evaluated)
      • 95th-Percentile Monte Carlo Max Drawdown <= 30.0%
    """
    pf = float(profit_factor) if np.isfinite(profit_factor) else 0.0
    pnl = float(net_pnl_usd) if np.isfinite(net_pnl_usd) else 0.0
    trades = int(total_trades or 0)

    reasons: List[str] = []
    if pf < 1.35:
        reasons.append(f"Profit Factor {pf:.2f} < 1.35")
    if pnl <= 0.0:
        reasons.append(f"Net P&L ${pnl:.2f} <= 0")
    if trades < 30:
        reasons.append(f"Trade Count {trades} < 30")

    sharpe_decay: Optional[float] = None
    if oos_sharpe is not None and is_sharpe is not None:
        is_s = float(is_sharpe) if np.isfinite(is_sharpe) else 0.0
        oos_s = float(oos_sharpe) if np.isfinite(oos_sharpe) else 0.0
        if is_s > 1e-6:
            sharpe_decay = round(oos_s / is_s, 3)
        elif oos_s > 0.0:
            sharpe_decay = 1.0
        else:
            sharpe_decay = 0.0
        if oos_s <= 0.0 or sharpe_decay < 0.50:
            reasons.append(f"OOS/IS Sharpe Decay {sharpe_decay:.2f} < 0.50")

    dd_val: Optional[float] = None
    if mc_p95_max_dd_pct is not None:
        dd_val = round(float(mc_p95_max_dd_pct), 2) if np.isfinite(mc_p95_max_dd_pct) else 100.0
        if dd_val > 30.0:
            reasons.append(f"MC P95 Max DD {dd_val:.1f}% > 30.0%")

    passed = len(reasons) == 0
    return {
        "passed": passed,
        "reasons": reasons,
        "thresholds": {
            "min_profit_factor": 1.35,
            "min_net_pnl_usd": 0.0,
            "min_trade_count": 30,
            "min_oos_is_sharpe_decay": 0.50,
            "max_mc_p95_dd_pct": 30.0,
        },
        "metrics": {
            "profit_factor": round(pf, 3),
            "net_pnl_usd": round(pnl, 2),
            "total_trades": trades,
            "oos_is_sharpe_decay": sharpe_decay,
            "mc_p95_max_dd_pct": dd_val,
        },
    }


def run_walk_forward(
    df_ohlcv: pd.DataFrame,
    engine_cls: Any,
    bt_cfg: Any,
    train_ratio: float = 0.70,
) -> Dict[str, Any]:
    """
    Split OHLCV chronologically into 70% In-Sample (Train) and 30% Out-of-Sample
    (Unseen Test) and run independent backtests on each split.
    """
    n = len(df_ohlcv)
    split_idx = int(n * train_ratio)
    if split_idx < 80 or (n - split_idx) < 80:
        return {
            "available": False,
            "reason": "Insufficient candles for 70/30 Walk-Forward split.",
        }

    df_train = df_ohlcv.iloc[:split_idx]
    df_test = df_ohlcv.iloc[split_idx:]

    res_is = engine_cls(bt_cfg).run(df_train)
    res_oos = engine_cls(bt_cfg).run(df_test)

    is_pf = _safe_finite(res_is.metrics.get("profit_factor", 0.0))
    oos_pf = _safe_finite(res_oos.metrics.get("profit_factor", 0.0))
    is_sharpe = _safe_finite(res_is.metrics.get("sharpe_ratio", 0.0))
    oos_sharpe = _safe_finite(res_oos.metrics.get("sharpe_ratio", 0.0))
    sharpe_decay = round(oos_sharpe / is_sharpe, 3) if is_sharpe > 1e-6 else (1.0 if oos_sharpe > 0 else 0.0)
    passed = oos_pf >= 1.0 and _safe_finite(res_oos.metrics.get("net_pnl_usd", 0.0)) > 0 and sharpe_decay >= 0.50

    return sanitize_for_json({
        "available": True,
        "train_bars": len(df_train),
        "test_bars": len(df_test),
        "in_sample": res_is.metrics,
        "out_of_sample": res_oos.metrics,
        "is_sharpe": round(is_sharpe, 3),
        "oos_sharpe": round(oos_sharpe, 3),
        "oos_is_sharpe_decay": sharpe_decay,
        "passed": passed,
        "verdict": (
            f"PASS — Unseen 30% OOS stayed profitable (PF {oos_pf:.2f} vs IS {is_pf:.2f}, Sharpe Decay {sharpe_decay:.2f})"
            if passed
            else f"FAIL — Unseen 30% OOS degraded (PF {oos_pf:.2f} vs IS {is_pf:.2f}, Sharpe Decay {sharpe_decay:.2f})"
        ),
    })


def permute_ohlc_bars(
    df: pd.DataFrame,
    start_index: int = 0,
    seed: Optional[int] = None,
) -> pd.DataFrame:
    """
    Timothy Masters' Statistical Log-Return Bar Permutation (MCPT).

    Keeps bars [0..start_index] intact as historical anchor, then independently
    shuffles inter-bar gap returns (log_open[t] - log_close[t-1]) and joint
    intra-bar (r_h, r_l, r_c, volume) profiles for t > start_index so overall drift
    and volatility match while serial autocorrelation is destroyed.
    """
    if df.empty or len(df) < 4:
        return df.copy()

    n = len(df)
    anchor = max(0, min(int(start_index), n - 2))
    rng = np.random.default_rng(seed)

    log_o = np.log(np.maximum(df["open"].to_numpy(dtype=float), 1e-12))
    log_h = np.log(np.maximum(df["high"].to_numpy(dtype=float), 1e-12))
    log_l = np.log(np.maximum(df["low"].to_numpy(dtype=float), 1e-12))
    log_c = np.log(np.maximum(df["close"].to_numpy(dtype=float), 1e-12))
    vol = df["volume"].to_numpy(dtype=float) if "volume" in df.columns else np.zeros(n)

    perm_idx = np.arange(anchor + 1, n)
    if len(perm_idx) <= 1:
        return df.copy()

    # Relative inter-bar gaps and joint intra-bar shape vectors
    r_gap = log_o[perm_idx] - log_c[perm_idx - 1]
    r_h = log_h[perm_idx] - log_o[perm_idx]
    r_l = log_l[perm_idx] - log_o[perm_idx]
    r_c = log_c[perm_idx] - log_o[perm_idx]

    gap_order = rng.permutation(len(perm_idx))
    bar_order = rng.permutation(len(perm_idx))

    new_o = log_o.copy()
    new_h = log_h.copy()
    new_l = log_l.copy()
    new_c = log_c.copy()
    new_v = vol.copy()

    prev_close_log = float(new_c[anchor])
    for k, target_i in enumerate(perm_idx):
        g = float(r_gap[gap_order[k]])
        b = bar_order[k]
        o_log = prev_close_log + g
        c_log = o_log + float(r_c[b])
        h_log = max(o_log + float(r_h[b]), o_log, c_log)
        l_log = min(o_log + float(r_l[b]), o_log, c_log)

        new_o[target_i] = o_log
        new_h[target_i] = h_log
        new_l[target_i] = l_log
        new_c[target_i] = c_log
        new_v[target_i] = float(vol[perm_idx[b]])
        prev_close_log = c_log

    out = df.copy()
    perm_o = np.exp(new_o[anchor + 1 :])
    perm_c = np.exp(new_c[anchor + 1 :])
    perm_h = np.maximum(np.exp(new_h[anchor + 1 :]), np.maximum(perm_o, perm_c))
    perm_l = np.minimum(np.exp(new_l[anchor + 1 :]), np.minimum(perm_o, perm_c))

    out.iloc[anchor + 1 :, out.columns.get_loc("open")] = perm_o
    out.iloc[anchor + 1 :, out.columns.get_loc("high")] = perm_h
    out.iloc[anchor + 1 :, out.columns.get_loc("low")] = perm_l
    out.iloc[anchor + 1 :, out.columns.get_loc("close")] = perm_c
    if "volume" in out.columns:
        out.iloc[anchor + 1 :, out.columns.get_loc("volume")] = new_v[anchor + 1 :]
    return out


def compute_bar_profit_factor(returns: Sequence[float], positions: Sequence[float]) -> float:
    """
    Fast vector bar-by-bar Profit Factor:
        sum(positive PnL steps) / abs(sum(negative PnL steps)).
    Note: `positions[i]` is treated as already aligned with `returns[i]`.
    """
    ret_arr = np.asarray(returns, dtype=float)
    pos_arr = np.asarray(positions, dtype=float)
    if ret_arr.size == 0 or pos_arr.size == 0 or ret_arr.size != pos_arr.size:
        return 0.0
    pnl = ret_arr * pos_arr
    pnl = pnl[np.isfinite(pnl)]
    wins = float(np.sum(pnl[pnl > 0.0]))
    losses = float(np.abs(np.sum(pnl[pnl < 0.0])))
    if losses <= 1e-12:
        return 99.0 if wins > 1e-12 else 0.0
    return round(min(99.0, wins / losses), 4)


def _eval_signals_fast_pf(df_feat: pd.DataFrame, signals: Sequence[Any], split_idx: int = 0, oos: bool = False) -> tuple[float, int]:
    """Compute bar-level / trade-level Profit Factor quickly across signals for MCPT loops."""
    if not signals:
        return 0.0, 0
    ts = df_feat.index.to_numpy(dtype=np.int64)
    if len(ts) < 2:
        return 0.0, 0
    cutoff_ts = int(ts[split_idx]) if oos and split_idx < len(ts) else int(ts[0])
    filtered = [s for s in signals if (int(s.timestamp) >= cutoff_ts if oos else (int(s.timestamp) < int(ts[split_idx]) if split_idx > 0 else True))]
    if not filtered:
        return 0.0, 0

    highs = df_feat["high"].to_numpy(dtype=float)
    lows = df_feat["low"].to_numpy(dtype=float)
    closes = df_feat["close"].to_numpy(dtype=float)
    ts_to_pos = {int(t): idx for idx, t in enumerate(ts)}

    wins = 0.0
    losses = 0.0
    n_trades = 0
    for sig in filtered:
        idx = ts_to_pos.get(int(sig.timestamp))
        if idx is None or idx + 1 >= len(ts):
            continue
        entry = float(sig.entry_price)
        sl = float(sig.stop_loss)
        tp = float(sig.take_profit)
        risk = abs(entry - sl)
        if risk <= 0:
            continue
        r_mult = 0.0
        max_j = min(len(ts), idx + 64)
        for j in range(idx + 1, max_j):
            if sig.side == "LONG":
                if lows[j] <= sl:
                    r_mult = -1.0
                    break
                if highs[j] >= tp:
                    r_mult = abs(tp - entry) / risk
                    break
            else:
                if highs[j] >= sl:
                    r_mult = -1.0
                    break
                if lows[j] <= tp:
                    r_mult = abs(entry - tp) / risk
                    break
        else:
            exit_px = float(closes[max_j - 1])
            r_mult = ((exit_px - entry) if sig.side == "LONG" else (entry - exit_px)) / risk
        # Deduct conservative 0.08R fee/slippage drag
        net_r = r_mult - 0.08
        n_trades += 1
        if net_r >= 0:
            wins += net_r
        else:
            losses += abs(net_r)

    if n_trades == 0:
        return 0.0, 0
    if losses <= 1e-12:
        return (99.0 if wins > 0 else 0.0), n_trades
    return round(min(99.0, wins / losses), 4), n_trades


def run_mcpt_and_walk_forward_gate(
    *,
    df_ohlcv: pd.DataFrame,
    strategy_id: str,
    symbol: str = "ETHUSD",
    engine_cls: Any = None,
    bt_cfg: Any = None,
    n_insample_perms: int = 100,
    n_wf_perms: int = 60,
    train_ratio: float = 0.70,
    seed: int = 42,
    strict_trend_only: bool = False,
) -> Dict[str, Any]:
    """
    Run combined Walk-Forward + Monte Carlo Permutation Test (MCPT) Promotion Gate:
      Promoted ONLY IF:
        • in_sample_pf        >= 1.25
        • oos_walk_forward_pf >= 1.20
        • insample_mcpt_p     <= 0.01
        • walk_forward_mcpt_p <= 0.05
    """
    from core.features import compute_features
    from core.strategies import get_strategy
    from risk.gatekeeper import evaluate_trend_is_our_friend

    n = len(df_ohlcv)
    split_idx = int(n * train_ratio)
    if df_ohlcv.empty or split_idx < 80 or (n - split_idx) < 60:
        return {
            "symbol": symbol.upper(),
            "strategy_id": strategy_id,
            "available": False,
            "promoted_to_live": False,
            "status": "RESEARCH_ONLY",
            "in_sample_pf": 0.0,
            "oos_walk_forward_pf": 0.0,
            "insample_mcpt_p": 1.0,
            "walk_forward_mcpt_p": 1.0,
            "in_sample_trades": 0,
            "oos_trades": 0,
            "verdict": "Insufficient historical candles for Walk-Forward + MCPT validation.",
            "trades": [],
        }

    def _run_sig_filter(df_f: pd.DataFrame, start_pos: int = 0, end_pos: Optional[int] = None) -> List[Any]:
        strat = get_strategy(strategy_id)
        sigs = strat.generate_signals(df_f)
        ts_arr = df_f.index.to_numpy(dtype=np.int64)
        lo_ts = int(ts_arr[start_pos]) if start_pos < len(ts_arr) else int(ts_arr[0])
        hi_ts = int(ts_arr[end_pos - 1]) if (end_pos is not None and end_pos - 1 < len(ts_arr)) else int(ts_arr[-1])
        scoped = [s for s in sigs if lo_ts <= int(s.timestamp) <= hi_ts]
        if not strict_trend_only:
            return scoped
        ts_map = {int(t): idx for idx, t in enumerate(ts_arr)}
        kept: List[Any] = []
        for s in scoped:
            idx = ts_map.get(int(s.timestamp))
            if idx is None:
                continue
            row = df_f.iloc[idx]
            td = evaluate_trend_is_our_friend(
                symbol=symbol,
                side=s.side,
                daily_bias=str(row.get("daily_bias", "NEUTRAL")),
                h1_bias=str(row.get("h1_bias", "NEUTRAL")),
                m15_bias=str(row.get("m15_bias", "NEUTRAL")),
                adx_14=float(row.get("adx_14", 18.0) or 18.0),
                rr_ratio=float(s.risk_reward),
                raw_probability=float(s.alpha_score),
                strict_trend_only=True,
            )
            if td.approved:
                kept.append(s)
        return kept

    is_sharpe = 0.0
    oos_sharpe = 0.0
    net_pnl_total = 0.0
    mc_p95_dd = 0.0
    df_feat_real = compute_features(df_ohlcv)
    if engine_cls is not None and bt_cfg is not None:
        df_train = df_ohlcv.iloc[:split_idx]
        df_test = df_ohlcv.iloc[split_idx:]
        res_is = engine_cls(bt_cfg).run(df_train)
        res_oos = engine_cls(bt_cfg).run(df_test)
        is_pf = _safe_finite(res_is.metrics.get("profit_factor", 0.0))
        oos_pf = _safe_finite(res_oos.metrics.get("profit_factor", 0.0))
        is_sharpe = _safe_finite(res_is.metrics.get("sharpe_ratio", 0.0))
        oos_sharpe = _safe_finite(res_oos.metrics.get("sharpe_ratio", 0.0))
        net_pnl_total = _safe_finite(res_is.metrics.get("net_pnl_usd", 0.0)) + _safe_finite(res_oos.metrics.get("net_pnl_usd", 0.0))
        is_trades = int(res_is.metrics.get("total_trades", 0))
        oos_trades = int(res_oos.metrics.get("total_trades", 0))
        oos_trade_list = list(res_oos.trades)
        combined_trades = list(res_is.trades) + oos_trade_list
        if combined_trades:
            mc_res = run_monte_carlo(combined_trades, initial_capital=float(getattr(bt_cfg, "initial_capital", 10000.0)), n_runs=150)
            mc_p95_dd = _safe_finite(mc_res.get("p95_max_drawdown_pct", 0.0))
    else:
        sigs_is = _run_sig_filter(df_feat_real, 0, split_idx)
        sigs_oos = _run_sig_filter(df_feat_real, split_idx, n)
        is_pf, is_trades = _eval_signals_fast_pf(df_feat_real, sigs_is, split_idx=split_idx, oos=False)
        oos_pf, oos_trades = _eval_signals_fast_pf(df_feat_real, sigs_oos, split_idx=split_idx, oos=True)
        oos_trade_list = []

    sharpe_decay = round(oos_sharpe / is_sharpe, 3) if is_sharpe > 1e-6 else (1.0 if oos_sharpe > 0 else 0.0)

    # Fast in-sample MCPT p-value (only shuffle in-sample train segment)
    df_train_only = df_ohlcv.iloc[:split_idx]
    beat_is = 0
    n_is_p = max(10, int(n_insample_perms))
    for k in range(n_is_p):
        perm_df = permute_ohlc_bars(df_train_only, start_index=0, seed=seed + k)
        perm_feat = compute_features(perm_df)
        perm_sigs = _run_sig_filter(perm_feat, 0, len(perm_feat))
        perm_pf, _ = _eval_signals_fast_pf(perm_feat, perm_sigs, split_idx=0, oos=False)
        if perm_pf >= is_pf:
            beat_is += 1
    insample_p = round((beat_is + 1) / (n_is_p + 1), 4)

    # Walk-Forward OOS MCPT p-value (anchor train segment, permute OOS only)
    beat_wf = 0
    n_wf_p = max(10, int(n_wf_perms))
    for k in range(n_wf_p):
        perm_wf_df = permute_ohlc_bars(df_ohlcv, start_index=split_idx - 1, seed=seed + 10_000 + k)
        perm_wf_feat = compute_features(perm_wf_df)
        perm_wf_sigs = _run_sig_filter(perm_wf_feat, split_idx, len(perm_wf_feat))
        perm_wf_pf, _ = _eval_signals_fast_pf(perm_wf_feat, perm_wf_sigs, split_idx=split_idx, oos=True)
        if perm_wf_pf >= oos_pf:
            beat_wf += 1
    wf_p = round((beat_wf + 1) / (n_wf_p + 1), 4)

    survival_gate = evaluate_strategy_survival_gate(
        profit_factor=oos_pf if engine_cls is not None else min(is_pf, oos_pf),
        net_pnl_usd=net_pnl_total if engine_cls is not None else (oos_pf - 1.0),
        total_trades=is_trades + oos_trades,
        oos_sharpe=oos_sharpe if engine_cls is not None else None,
        is_sharpe=is_sharpe if engine_cls is not None else None,
        mc_p95_max_dd_pct=mc_p95_dd if engine_cls is not None else None,
    )

    promoted = bool(
        is_pf >= 1.25
        and oos_pf >= 1.20
        and insample_p <= 0.01
        and wf_p <= 0.05
        and is_trades >= 3
        and oos_trades >= 2
    )

    reasons: List[str] = []
    if is_pf < 1.25:
        reasons.append(f"IS PF {is_pf:.2f} < 1.25")
    if oos_pf < 1.20:
        reasons.append(f"OOS PF {oos_pf:.2f} < 1.20")
    if insample_p > 0.01:
        reasons.append(f"IS MCPT p={insample_p:.3f} > 0.01")
    if wf_p > 0.05:
        reasons.append(f"WF MCPT p={wf_p:.3f} > 0.05")
    if not promoted and not reasons:
        reasons.append("Insufficient sample trades")

    verdict = (
        f"LIVE PROMOTED — Passed WF + MCPT gate (IS PF {is_pf:.2f}, OOS PF {oos_pf:.2f}, IS p={insample_p:.3f}, WF p={wf_p:.3f})"
        if promoted
        else f"RESEARCH ONLY — Failed gate ({'; '.join(reasons)})"
    )

    return sanitize_for_json({
        "symbol": symbol.upper(),
        "strategy_id": strategy_id,
        "available": True,
        "promoted_to_live": promoted,
        "status": "LIVE_PROMOTED" if promoted else "RESEARCH_ONLY",
        "in_sample_pf": round(is_pf, 3),
        "oos_walk_forward_pf": round(oos_pf, 3),
        "is_sharpe": round(is_sharpe, 3),
        "oos_sharpe": round(oos_sharpe, 3),
        "oos_is_sharpe_decay": sharpe_decay,
        "mc_p95_max_dd_pct": round(mc_p95_dd, 2),
        "survival_gate": survival_gate,
        "insample_mcpt_p": insample_p,
        "walk_forward_mcpt_p": wf_p,
        "in_sample_trades": is_trades,
        "oos_trades": oos_trades,
        "n_insample_perms": n_is_p,
        "n_wf_perms": n_wf_p,
        "verdict": verdict,
        "trades": oos_trade_list,
    })
