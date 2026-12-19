"""
Quant Hydra — backend/timesfm_cone.py
=====================================
TimesFM 2.5 Probabilistic 12-Bar Range Cone (`P10 - P90`) + TP Bounding.

Attempts to load `timesfm.TimesFM_2p5_200M_torch.from_pretrained(
"google/timesfm-2.5-200m-pytorch")`; when `timesfm` or HuggingFace weights are not
installed/downloaded locally, cleanly falls back to a causal ATR(14) + drift
quantile volatility cone (`P10`, `P25`, `P50`, `P75`, `P90`).

Supports:
  - 12-bar forward quantile cones on `15m` / `1h` (and all standard TFs)
  - Automatic capping of TradeSignal TPs sitting outside the `P90` upper
    (or `P10` lower) forecast cone bound so unrealistic targets are bounded.
"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from core.data_collector import RESOLUTION_SECONDS, normalize_resolution

logger = logging.getLogger(__name__)

_TIMESFM_MODEL_CACHE: Optional[Any] = None
_TIMESFM_TRIED: bool = False


def _load_timesfm_model() -> Optional[Any]:
    """Attempt lazy load of TimesFM 2.5 200M PyTorch weights without crashing offline."""
    global _TIMESFM_MODEL_CACHE, _TIMESFM_TRIED
    if _TIMESFM_TRIED:
        return _TIMESFM_MODEL_CACHE
    _TIMESFM_TRIED = True
    try:
        import timesfm  # type: ignore

        cls = getattr(timesfm, "TimesFM_2p5_200M_torch", None)
        if cls is None:
            return None
        model = cls.from_pretrained("google/timesfm-2.5-200m-pytorch")
        if hasattr(timesfm, "ForecastConfig") and hasattr(model, "compile"):
            try:
                model.compile(
                    timesfm.ForecastConfig(
                        max_context=512,
                        max_horizon=32,
                        normalize_inputs=True,
                        use_continuous_quantile_head=True,
                    )
                )
            except Exception as comp_exc:
                logger.debug("TimesFM compile optional step skipped: %s", comp_exc)
        _TIMESFM_MODEL_CACHE = model
        logger.info("Loaded TimesFM 2.5 200M PyTorch weights cleanly.")
    except Exception as exc:
        logger.info("TimesFM 2.5 weights unavailable locally (%s); using ATR quantile cone fallback.", exc)
        _TIMESFM_MODEL_CACHE = None
    return _TIMESFM_MODEL_CACHE


def _atr_fallback_cone(
    df: pd.DataFrame,
    horizon: int,
    res_secs: int,
) -> Tuple[str, List[Dict[str, Any]]]:
    tail = df.iloc[-min(len(df), 300):]
    c_ser = tail["close"].astype(float)
    h_ser = tail["high"].astype(float)
    l_ser = tail["low"].astype(float)
    closes = c_ser.to_numpy(dtype=float)
    highs = h_ser.to_numpy(dtype=float)
    lows = l_ser.to_numpy(dtype=float)

    last_close = float(closes[-1])
    prev_close = c_ser.shift(1)
    tr = pd.concat(
        [
            h_ser - l_ser,
            (h_ser - prev_close).abs(),
            (l_ser - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr14_val = float(tr.ewm(alpha=1.0 / 14.0, min_periods=1, adjust=False).mean().iloc[-1])
    if not (math.isfinite(atr14_val) and atr14_val > 0):
        atr14_val = max(last_close * 0.005, float(np.mean(np.maximum(highs - lows, 1e-6))))

    ema21 = float(c_ser.ewm(span=21, adjust=False).mean().iloc[-1])
    ema50 = float(c_ser.ewm(span=50, adjust=False).mean().iloc[-1])
    raw_drift_bar = ((ema21 - ema50) / max(abs(ema50), 1e-9)) * last_close * 0.035
    drift_bar = float(np.clip(raw_drift_bar, -0.18 * atr14_val, 0.18 * atr14_val))

    rets = np.diff(closes[-min(len(closes), 96):]) / np.maximum(closes[-min(len(closes), 96):-1], 1e-9)
    ret_std_px = float(np.std(rets)) * last_close if len(rets) > 10 else atr14_val * 0.55
    step_sigma = max(ret_std_px, atr14_val * 0.62)

    if "timestamp" in df.columns:
        last_ts = int(df["timestamp"].iloc[-1])
    else:
        last_ts = int(df.index[-1])

    bands: List[Dict[str, Any]] = []
    for h in range(1, horizon + 1):
        scale = math.sqrt(float(h)) * 1.12
        mid = max(last_close * 0.05, last_close + drift_bar * float(h))
        p10 = max(last_close * 0.05, mid - 1.2816 * step_sigma * scale)
        p25 = max(last_close * 0.05, mid - 0.6745 * step_sigma * scale)
        p50 = mid
        p75 = mid + 0.6745 * step_sigma * scale
        p90 = mid + 1.2816 * step_sigma * scale
        bands.append({
            "step": h,
            "time": int(last_ts + h * res_secs),
            "p10": round(p10, 4),
            "p25": round(p25, 4),
            "p50": round(p50, 4),
            "p75": round(p75, 4),
            "p90": round(p90, 4),
        })
    return "atr_quantile_fallback", bands


def forecast_range_cone(
    df_ohlcv: pd.DataFrame,
    *,
    resolution: str = "15m",
    horizon: int = 12,
    use_timesfm: bool = True,
) -> Dict[str, Any]:
    """
    Generate a 12-bar probabilistic `P10 - P90` forecast range cone using
    TimesFM 2.5 (when weights exist) or ATR quantile volatility scaling.
    """
    res = normalize_resolution(resolution)
    res_secs = int(RESOLUTION_SECONDS.get(res, 900))
    h_steps = max(3, min(32, int(horizon)))
    if df_ohlcv is None or df_ohlcv.empty or len(df_ohlcv) < 10:
        return {
            "available": False,
            "model_source": "unavailable",
            "resolution": res,
            "horizon": h_steps,
            "last_ts": 0,
            "last_close": 0.0,
            "p10_terminal": None,
            "p50_terminal": None,
            "p90_terminal": None,
            "bands": [],
        }

    work = df_ohlcv.copy()
    closes = pd.to_numeric(work["close"], errors="coerce").dropna().to_numpy(dtype=float)
    last_close = float(closes[-1])
    last_ts = int(work["timestamp"].iloc[-1]) if "timestamp" in work.columns else int(work.index[-1])

    model_source = "atr_quantile_fallback"
    bands: Optional[List[Dict[str, Any]]] = None

    if use_timesfm:
        model = _load_timesfm_model()
        if model is not None:
            try:
                ctx = closes[-min(len(closes), 512):].astype(np.float32)
                point_fc, quant_fc = model.forecast(horizon=h_steps, inputs=[ctx])
                pt = np.asarray(point_fc[0], dtype=float)
                qt = np.asarray(quant_fc[0], dtype=float) if quant_fc is not None else None
                out_bands: List[Dict[str, Any]] = []
                for step_i in range(h_steps):
                    mid = float(pt[step_i])
                    if qt is not None and qt.ndim == 2 and qt.shape[1] >= 9:
                        p10, p25, p50, p75, p90 = (
                            float(qt[step_i, 1]),
                            float(qt[step_i, 3]),
                            float(qt[step_i, 5]),
                            float(qt[step_i, 7]),
                            float(qt[step_i, 9 if qt.shape[1] > 9 else -1]),
                        )
                    else:
                        spread = max(last_close * 0.004, abs(mid - last_close) * 0.8 + last_close * 0.003) * math.sqrt(step_i + 1)
                        p10, p25, p50, p75, p90 = mid - 1.28 * spread, mid - 0.67 * spread, mid, mid + 0.67 * spread, mid + 1.28 * spread
                    lo_px = last_close * 0.05
                    p10, p25, p50 = max(lo_px, p10), max(lo_px, p25), max(lo_px, p50)
                    p75, p90 = max(p50, p75), max(p75, p90)
                    out_bands.append({
                        "step": step_i + 1,
                        "time": int(last_ts + (step_i + 1) * res_secs),
                        "p10": round(p10, 4),
                        "p25": round(p25, 4),
                        "p50": round(p50, 4),
                        "p75": round(p75, 4),
                        "p90": round(p90, 4),
                    })
                bands = out_bands
                model_source = "timesfm_2_5_200m"
            except Exception as exc:
                logger.warning("TimesFM inference fallback triggered: %s", exc)
                bands = None

    if bands is None:
        model_source, bands = _atr_fallback_cone(work, h_steps, res_secs)

    term = bands[-1] if bands else {}
    return {
        "available": True,
        "model_source": model_source,
        "resolution": res,
        "horizon": h_steps,
        "last_ts": last_ts,
        "last_close": round(last_close, 4),
        "p10_terminal": term.get("p10"),
        "p50_terminal": term.get("p50"),
        "p90_terminal": term.get("p90"),
        "upper_envelope": max((b["p90"] for b in bands), default=last_close),
        "lower_envelope": min((b["p10"] for b in bands), default=last_close),
        "bands": bands,
    }


def cap_tp_by_timesfm_p90(
    *,
    entry: float,
    side: str,
    tp_price: float,
    sl_price: float,
    cone: Dict[str, Any],
) -> Tuple[float, bool, Optional[float]]:
    """
    Bound `tp_price` so targets never extend beyond the TimesFM 2.5 `P90` envelope
    (or `P10` lower envelope for SHORT setups), preserving valid `SL < Entry < TP`.
    """
    bands = cone.get("bands") or []
    if not bands or not (math.isfinite(entry) and math.isfinite(tp_price) and math.isfinite(sl_price)):
        return round(float(tp_price), 4), False, None

    risk = max(abs(entry - sl_price), 1e-6)
    if side == "LONG":
        p90_bound = float(max(b["p90"] for b in bands))
        if tp_price > p90_bound and p90_bound > entry + 0.5 * risk:
            return round(p90_bound, 4), True, round(p90_bound, 4)
        return round(float(tp_price), 4), False, round(p90_bound, 4)

    p10_bound = float(min(b["p10"] for b in bands))
    if tp_price < p10_bound and p10_bound < entry - 0.5 * risk and p10_bound > 0:
        return round(p10_bound, 4), True, round(p10_bound, 4)
    return round(float(tp_price), 4), False, round(p10_bound, 4)
