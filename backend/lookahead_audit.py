"""
Quant Hydra — backend/lookahead_audit.py
========================================
Automated Zero-Lookahead Bias Audit verifying that indicators, MTF features,
and strategy signals produce bit-identical outputs up to `t` when run on
truncated prefixes `df[:t]` versus the full historical dataset `df[:N]`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from backend.indicators import compute_single_indicator
from core.features import compute_features
from core.strategies import STRATEGY_NAMES, get_strategy

DEFAULT_AUDIT_INDICATORS: tuple[str, ...] = (
    "squeeze_momentum",
    "kalman_supertrend",
    "wavetrend",
    "knn_grader",
    "lux_trendlines",
    "rsi",
    "atr",
)

DEFAULT_AUDIT_FEATURES: tuple[str, ...] = (
    "ema_21",
    "ema_50",
    "ema_200",
    "adx_14",
    "rsi_14",
    "atr_14",
    "bull_sweep",
    "bear_sweep",
    "bull_fvg",
    "bear_fvg",
    "h1_bias",
    "h4_bias",
    "daily_bias",
)


def _compare_numeric_arrays(
    full_vals: Sequence[Any],
    trunc_vals: Sequence[Any],
    cutoff_len: int,
    tol: float = 1e-7,
) -> Optional[str]:
    lim = min(cutoff_len, len(full_vals), len(trunc_vals))
    if lim <= 0:
        return None
    for idx in range(lim):
        a = full_vals[idx]
        b = trunc_vals[idx]
        if a is None and b is None:
            continue
        if (a is None) != (b is None):
            # Allow bool False vs None? Only fail if finite values diverge
            return f"index {idx}: full={a} vs trunc={b}"
        if isinstance(a, (bool, np.bool_)) or isinstance(b, (bool, np.bool_)):
            if bool(a) != bool(b):
                return f"index {idx}: full={a} vs trunc={b}"
            continue
        try:
            fa = float(a)
            fb = float(b)
        except (TypeError, ValueError):
            if str(a) != str(b):
                return f"index {idx}: full={a} vs trunc={b}"
            continue
        if not np.isfinite(fa) and not np.isfinite(fb):
            continue
        if abs(fa - fb) > tol:
            return f"index {idx}: full={fa:.8f} vs trunc={fb:.8f}"
    return None


def _primary_series_key(ind_id: str, data: Dict[str, Any]) -> Optional[str]:
    for cand in ("histogram", "line", "wt1", "grades", "upper", "rsi", "atr", "values"):
        if cand in data and isinstance(data[cand], list):
            return cand
    return None


def run_lookahead_audit(
    df_ohlcv: pd.DataFrame,
    *,
    strategy_names: Optional[Sequence[str]] = None,
    indicator_ids: Optional[Sequence[str]] = None,
    sample_fractions: Sequence[float] = (0.65, 0.85),
    tolerance: float = 1e-6,
) -> Dict[str, Any]:
    """
    Compare truncated prefix runs `df[:t]` against full `df[:N]` across indicators,
    feature columns, and strategies. Any divergence in `[0..t-1]` indicates future leakage.
    """
    if df_ohlcv is None or len(df_ohlcv) < 120:
        return {
            "passed": False,
            "bars_total": 0 if df_ohlcv is None else len(df_ohlcv),
            "error": "Need at least 120 bars for lookahead audit.",
            "violations": ["Insufficient bars (< 120)"],
            "indicator_checks": [],
            "feature_checks": [],
            "strategy_checks": [],
        }

    work = df_ohlcv.copy()
    n = len(work)
    cutoffs = sorted(
        {
            max(80, min(n - 10, int(round(n * float(f)))))
            for f in sample_fractions
        }
    )

    ind_list = list(indicator_ids or DEFAULT_AUDIT_INDICATORS)
    strat_list = list(strategy_names or STRATEGY_NAMES)

    feat_full = compute_features(work)
    full_inds = {iid: compute_single_indicator(work, iid) for iid in ind_list}
    full_sigs = {
        sname: [
            (int(s.timestamp), s.side, round(float(s.entry_price), 4), round(float(s.stop_loss), 4), round(float(s.take_profit), 4))
            for s in get_strategy(sname).generate_signals(feat_full)
        ]
        for sname in strat_list
    }

    violations: List[str] = []
    ind_checks: List[Dict[str, Any]] = []
    feat_checks: List[Dict[str, Any]] = []
    strat_checks: List[Dict[str, Any]] = []

    for t in cutoffs:
        sub_df = work.iloc[:t].copy()
        feat_sub = compute_features(sub_df)
        cutoff_ts = int(sub_df.index[-1]) if not sub_df.empty else 0

        # 1. Check features strictly on prefix [0..t]
        for col in DEFAULT_AUDIT_FEATURES:
            if col not in feat_full.columns or col not in feat_sub.columns:
                continue
            mismatch = _compare_numeric_arrays(
                feat_full[col].iloc[:t].tolist(),
                feat_sub[col].tolist(),
                t,
                tol=tolerance,
            )
            ok = mismatch is None
            feat_checks.append({"cutoff": t, "column": col, "passed": ok, "detail": mismatch or "ok"})
            if not ok:
                violations.append(f"Feature `{col}` @ cutoff {t}: {mismatch}")

        # 2. Check indicators strictly on prefix [0..t]
        for iid in ind_list:
            sub_ind = compute_single_indicator(sub_df, iid)
            key = _primary_series_key(iid, full_inds[iid]["data"])
            if key is None:
                ind_checks.append({"cutoff": t, "indicator": iid, "passed": True, "detail": "ok"})
                continue
            mismatch = _compare_numeric_arrays(
                full_inds[iid]["data"].get(key, [])[:t],
                sub_ind["data"].get(key, []),
                t,
                tol=tolerance,
            )
            ok = mismatch is None
            ind_checks.append({"cutoff": t, "indicator": iid, "passed": ok, "detail": mismatch or "ok"})
            if not ok:
                violations.append(f"Indicator `{iid}` ({key}) @ cutoff {t}: {mismatch}")

        # 3. Check causal signals up to cutoff_ts
        for sname in strat_list:
            sub_sigs = [
                (int(s.timestamp), s.side, round(float(s.entry_price), 4), round(float(s.stop_loss), 4), round(float(s.take_profit), 4))
                for s in get_strategy(sname).generate_signals(feat_sub)
                if int(s.timestamp) <= cutoff_ts
            ]
            pref_full = [rec for rec in full_sigs[sname] if rec[0] <= cutoff_ts]
            ok = sub_sigs == pref_full
            detail = "ok" if ok else f"trunc={len(sub_sigs)} vs full_prefix={len(pref_full)}"
            strat_checks.append({"cutoff": t, "strategy": sname, "passed": ok, "detail": detail})
            if not ok:
                violations.append(f"Strategy `{sname}` @ cutoff {t}: {detail}")

    return {
        "passed": len(violations) == 0,
        "bars_total": n,
        "checked_cutoffs": cutoffs,
        "violations": violations,
        "indicator_checks": ind_checks,
        "feature_checks": feat_checks,
        "strategy_checks": strat_checks,
    }
