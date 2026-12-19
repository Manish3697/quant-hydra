"""
Quant Hydra — backend/confluence_engine.py
==========================================
Unified Multi-Signal Confluence & Probability Engine.

Combines directional votes across:
  1. RP & ORB Sweep                      (weight 2.0)
  2. Retracement Finder (Fib OTE + FVG)  (weight 2.0)
  3. LuxAlgo Trendline Break             (weight 1.5)
  4. Brad Goh Market Structure           (weight 1.5)
  5. Fair Value Gaps & Supply/Demand     (weight 1.5)
  6. EMA 20 / 50 / 200 & Session VWAP    (weight 1.0)
  7. RSI (14) & Volume Spike             (weight 1.0)
  8. High-Confluence Candlestick Patterns(weight 1.0)
  9. Red Folder News Volatility Guard    (±15m risk penalty modifier)

Also clusters nearby institutional price levels (within `0.3 * ATR(14)`) into
ranked Confluence Zones (`3+` agreeing levels = High Probability Reaction Zone)
for the top-right Probability Radar HUD and Candlestick Pattern decluttering.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from backend.candlestick_patterns import detect_candlestick_patterns
from backend.indicators import (
    _clean_float,
    _normalize_ohlcv_df,
    _true_range,
    _wilder_rma,
    calc_ema,
    calc_kalman_supertrend,
    calc_knn_grader,
    calc_lux_sessions,
    calc_lux_trendlines,
    calc_orb_hit_map,
    calc_orderflow_sr,
    calc_pivots,
    calc_rsi,
    calc_squeeze_momentum,
    calc_volume_pane,
    calc_vwap,
    calc_wavetrend,
)
from backend.adaptive_brain import evaluate_adaptive_concept_snapshot
from backend.news_calendar import get_red_folder_calendar
from backend.strategies.qhs_strategy import QHSStrategy
from backend.strategies.retracement_finder import RetracementFinderStrategy
from backend.timesfm_cone import forecast_range_cone
from backend.whale_psychology import analyze_whale_psychology
from core.features import compute_features
from core.strategies.brad_goh_structure import BradGohStructureStrategy
from core.strategies.rp_strategy import RPStrategy


def _last_finite(seq: Sequence[Optional[float]]) -> Optional[float]:
    for val in reversed(seq or []):
        f = _clean_float(val)
        if f is not None:
            return f
    return None


def _bias_to_vote_label(vote: int) -> str:
    if vote > 0:
        return "Bullish"
    if vote < 0:
        return "Bearish"
    return "Neutral"


def collect_confluence_price_levels(
    *,
    close_now: float,
    atr14: float,
    df_feat: pd.DataFrame,
    lux_tl: Dict[str, Any],
    lux_sess: Dict[str, Any],
    bg_struct: Dict[str, Any],
    rp_ctx: Optional[Dict[str, Any]],
    rp_signals: Sequence[Any],
    ema20: Optional[float],
    ema50: Optional[float],
    ema200: Optional[float],
    vwap_latest: Optional[float],
    vwap_u1: Optional[float],
    vwap_l1: Optional[float],
    piv_latest: Dict[str, Optional[float]],
    rf_active_zones: Sequence[Dict[str, Any]] = (),
    rf_signals: Sequence[Any] = (),
    of_shelves: Sequence[Dict[str, Any]] = (),
    kalman_line: Optional[float] = None,
    whale_data: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Gather all active technical price levels with source labels & directional bias."""
    levels: List[Dict[str, Any]] = []

    def _add(tag: str, price: Any, bias_hint: str = "AUTO") -> None:
        p = _clean_float(price)
        if p is None or p <= 0.0:
            return
        if bias_hint == "AUTO":
            hint = "BEARISH" if p > close_now else ("BULLISH" if p < close_now else "NEUTRAL")
        else:
            hint = bias_hint
        levels.append({"tag": tag, "price": float(p), "bias": hint})

    # 1. LuxAlgo Trendlines
    tl_latest = lux_tl.get("latest") or {}
    _add("LuxAlgo Upper TL", tl_latest.get("upper"), "BEARISH")
    _add("LuxAlgo Lower TL", tl_latest.get("lower"), "BULLISH")

    # 2. LuxAlgo Sessions (Latest High / Low / Midpoints)
    for s_name, s_data in (lux_sess.get("latest_sessions") or {}).items():
        if not isinstance(s_data, dict):
            continue
        _add(f"{s_name} High", s_data.get("high"), "AUTO")
        _add(f"{s_name} Low", s_data.get("low"), "AUTO")
        _add(f"{s_name} Mid", s_data.get("mid"), "AUTO")

    # 3. RP & ORB Levels
    if isinstance(rp_ctx, dict):
        for key, tag in (
            ("orb_hi", "RP ORB High"),
            ("orb_lo", "RP ORB Low"),
            ("asia_ref_hi", "Asian Range High"),
            ("asia_ref_lo", "Asian Range Low"),
        ):
            arr = rp_ctx.get(key)
            if arr is not None and len(arr) > 0:
                _add(tag, arr[-1], "AUTO")
    if rp_signals:
        sig_last = rp_signals[-1]
        meta = getattr(sig_last, "metadata", None) or {}
        _add("RP Invalid SL", meta.get("rp_invalid_sl", sig_last.stop_loss), "BULLISH" if sig_last.side == "LONG" else "BEARISH")
        _add("RP Liq TP", meta.get("opposing_liquidity_tp", sig_last.take_profit), "BEARISH" if sig_last.side == "LONG" else "BULLISH")

    # 4. Brad Goh Unmitigated Supply/Demand Zones
    for z in (bg_struct.get("active_zones") or [])[-8:]:
        z_dir = str(z.get("dir", "")).upper()
        top_v = _clean_float(z.get("top"))
        bot_v = _clean_float(z.get("bottom"))
        if top_v is not None and bot_v is not None:
            mid_v = 0.5 * (top_v + bot_v)
            if z_dir == "DEMAND":
                _add("Brad Goh Demand", top_v, "BULLISH")
                _add("Brad Goh Demand Base", mid_v, "BULLISH")
            elif z_dir == "SUPPLY":
                _add("Brad Goh Supply", bot_v, "BEARISH")
                _add("Brad Goh Supply Core", mid_v, "BEARISH")

    # 5. Fair Value Gaps (FVG) from features
    if not df_feat.empty:
        row = df_feat.iloc[-1]
        for col, tag, hint in (
            ("fvg_bull_high", "Bull FVG Top", "BULLISH"),
            ("fvg_bull_low", "Bull FVG Bottom", "BULLISH"),
            ("fvg_bear_low", "Bear FVG Bottom", "BEARISH"),
            ("fvg_bear_high", "Bear FVG Top", "BEARISH"),
            ("external_high", "1H External High", "AUTO"),
            ("external_low", "1H External Low", "AUTO"),
        ):
            if col in row:
                _add(tag, row[col], hint)

    # 6. EMAs, VWAP & Pivots
    _add("EMA 20", ema20, "AUTO")
    _add("EMA 50", ema50, "AUTO")
    _add("EMA 200", ema200, "AUTO")
    _add("Session VWAP", vwap_latest, "AUTO")
    _add("VWAP +1σ", vwap_u1, "BEARISH")
    _add("VWAP -1σ", vwap_l1, "BULLISH")
    for pk, tag_lbl in (("p", "Daily Pivot P"), ("r1", "Pivot R1"), ("s1", "Pivot S1"), ("r2", "Pivot R2"), ("s2", "Pivot S2")):
        if pk in piv_latest:
            _add(tag_lbl, piv_latest.get(pk), "AUTO")

    # 7. Retracement Finder Fib 0.50-0.705 + FVG POIs
    for z in rf_active_zones[-2:]:
        is_bull = z.get("dir") == "BULL"
        _add("RF Fib+FVG Top", z.get("poi_top"), "BULLISH" if is_bull else "BEARISH")
        _add("RF Fib+FVG Bottom", z.get("poi_bot"), "BULLISH" if is_bull else "BEARISH")
    for rs in rf_signals[-2:]:
        rm = getattr(rs, "metadata", None) or {}
        _add("RF TP1", rm.get("tp1_price", getattr(rs, "take_profit", None)), "BEARISH" if rs.side == "LONG" else "BULLISH")

    # 8. OrderFlow Volume S/R & Kalman SuperTrend
    for sh in of_shelves[:4]:
        lbl = "OrderFlow Absorption" if sh.get("absorption") else "OrderFlow Vol Shelf"
        _add(lbl, sh.get("price_mid"), "BULLISH" if sh.get("role") == "SUPPORT" else "BEARISH")
    _add("Kalman SuperTrend", kalman_line, "AUTO")

    # 9. Whale $$$ Liquidity Pools & Absorption Zones
    if isinstance(whale_data, dict):
        for p in (whale_data.get("liquidity_lines") or [])[-8:]:
            if not p.get("swept"):
                _add(str(p.get("label") or "$$$ Pool"), p.get("price"), str(p.get("side") or "AUTO"))
        for tm in (whale_data.get("trap_markers") or [])[-6:]:
            if tm.get("kind") == "ABSORB":
                _add("Whale Absorption", tm.get("price"), str(tm.get("side") or "AUTO"))

    return levels


def cluster_confluence_levels(
    levels: Sequence[Dict[str, Any]],
    *,
    close_now: float,
    atr14: float,
    atr_cluster_mult: float = 0.30,
) -> Dict[str, Any]:
    """
    Cluster nearby technical levels within `atr_cluster_mult * ATR(14)` into ranked
    Confluence Zones (`>= 3` distinct agreeing tags = High Probability Reaction Zone).
    """
    tol = max(float(atr_cluster_mult) * float(atr14), float(close_now) * 0.0008, 1e-6)
    max_span = max(tol * 2.0, 1e-6)

    valid = sorted(
        [lv for lv in levels if _clean_float(lv.get("price")) is not None and float(lv["price"]) > 0],
        key=lambda x: float(x["price"]),
    )
    if not valid:
        return {
            "tolerance": round(tol, 4),
            "zones": [],
            "high_probability_zones": [],
            "top_upside_rejection": None,
            "top_downside_bounce": None,
        }

    raw_clusters: List[List[Dict[str, Any]]] = []
    current: List[Dict[str, Any]] = [valid[0]]
    for item in valid[1:]:
        p = float(item["price"])
        prev_p = float(current[-1]["price"])
        first_p = float(current[0]["price"])
        if (p - prev_p) <= tol and (p - first_p) <= max_span:
            current.append(item)
        else:
            raw_clusters.append(current)
            current = [item]
    raw_clusters.append(current)

    zones: List[Dict[str, Any]] = []
    for cl in raw_clusters:
        # Collapse duplicate source tags within same cluster
        seen_tags: Dict[str, Dict[str, Any]] = {}
        for lv in cl:
            t = str(lv["tag"])
            if t not in seen_tags:
                seen_tags[t] = lv
        unique_items = list(seen_tags.values())
        sig_count = len(unique_items)
        if sig_count < 2:
            continue

        prices = [float(x["price"]) for x in unique_items]
        low_p = min(prices)
        high_p = max(prices)
        mid_p = sum(prices) / len(prices)

        if low_p > close_now * 1.0003:
            direction = "Rejection Resistance"
            bias_side = "BEARISH"
        elif high_p < close_now * 0.9997:
            direction = "Bounce Support"
            bias_side = "BULLISH"
        else:
            bull_c = sum(1 for x in unique_items if x["bias"] == "BULLISH")
            bear_c = sum(1 for x in unique_items if x["bias"] == "BEARISH")
            direction = "Bounce Support" if bull_c > bear_c else ("Rejection Resistance" if bear_c > bull_c else "Pivot Battleground")
            bias_side = "BULLISH" if bull_c > bear_c else ("BEARISH" if bear_c > bull_c else "NEUTRAL")

        dist_pct = ((mid_p - close_now) / max(close_now, 1e-9)) * 100.0
        dist_atr = abs(mid_p - close_now) / max(atr14, 1e-9)
        zones.append({
            "low": round(low_p, 4),
            "high": round(high_p, 4),
            "mid": round(mid_p, 4),
            "signal_count": sig_count,
            "is_high_probability": bool(sig_count >= 3),
            "direction": direction,
            "bias": bias_side,
            "tags": [x["tag"] for x in unique_items],
            "distance_pct": round(dist_pct, 2),
            "distance_atr": round(dist_atr, 2),
        })

    # Rank: high probability (>=3) first, then higher signal count, then closer to current price
    zones.sort(key=lambda z: (0 if z["is_high_probability"] else 1, -z["signal_count"], z["distance_atr"]))

    high_prob = [z for z in zones if z["is_high_probability"]]
    upside = [z for z in zones if z["mid"] > close_now]
    downside = [z for z in zones if z["mid"] < close_now]

    # Prefer nearest >=3 zone within 6 ATR; fallback to highest signal count on that side
    upside_hp = [z for z in upside if z["is_high_probability"] and z["distance_atr"] <= 6.0]
    downside_hp = [z for z in downside if z["is_high_probability"] and z["distance_atr"] <= 6.0]

    upside_sorted = sorted(upside_hp or upside, key=lambda z: (-z["signal_count"], z["distance_atr"]))
    downside_sorted = sorted(downside_hp or downside, key=lambda z: (-z["signal_count"], z["distance_atr"]))

    return {
        "tolerance": round(tol, 4),
        "zones": zones[:12],
        "high_probability_zones": high_prob[:8],
        "top_upside_rejection": upside_sorted[0] if upside_sorted else None,
        "top_downside_bounce": downside_sorted[0] if downside_sorted else None,
    }


def evaluate_confluence(
    symbol: str,
    df_ohlcv: pd.DataFrame,
    *,
    df_feat: Optional[pd.DataFrame] = None,
    resolution: str = "15m",
    strategy: str = "rp-strategy",
    currencies: Sequence[str] = ("USD",),
    news_payload: Optional[Dict[str, Any]] = None,
    ticker: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compute Unified Multi-Signal Confluence Votes, Overall Directional Probabilities,
    Clustered High-Probability Reaction Zones, and Red Folder News Volatility Guard.
    """
    work = _normalize_ohlcv_df(df_ohlcv)
    news = news_payload if news_payload is not None else get_red_folder_calendar(currencies=currencies)

    if work.empty or len(work) < 30:
        return {
            "symbol": str(symbol).upper(),
            "resolution": str(resolution),
            "timestamp": 0,
            "close": 0.0,
            "atr_14": 0.0,
            "bullish_prob": 0.0,
            "bearish_prob": 0.0,
            "neutral_prob": 100.0,
            "dominant_bias": "NEUTRAL / CHOP",
            "agree_count": 0,
            "total_votes": 8,
            "agreeing_indicators": [],
            "disagreeing_indicators": [],
            "neutral_indicators": [],
            "votes": [],
            "confluence_zones": [],
            "high_probability_zones": [],
            "top_upside_rejection": None,
            "top_downside_bounce": None,
            "cluster_tolerance": 0.0,
            "news_guard": {
                "is_danger_window": bool(news.get("is_danger_window")),
                "penalty_pct": 30.0 if news.get("is_danger_window") else 0.0,
                "active_danger_event": news.get("active_danger_event"),
                "next_event": news.get("next_event"),
                "source_status": news.get("source_status", "OFFLINE_FALLBACK"),
            },
        }

    # Build feature frame using integer timestamps index
    if df_feat is None or df_feat.empty:
        feat_in = work.copy()
        feat_in.index = pd.Index(feat_in["timestamp"].to_numpy(dtype=np.int64), name="timestamp")
        feat_df = compute_features(feat_in)
    else:
        feat_df = df_feat

    ts_arr = work["timestamp"].to_numpy(dtype=np.int64)
    last_ts = int(ts_arr[-1])
    bar_sec = int(np.median(np.diff(ts_arr))) if len(ts_arr) > 1 else 900
    close_now = float(work["close"].iloc[-1])

    tr = _true_range(work["high"], work["low"], work["close"])
    atr_series = _wilder_rma(tr, 14)
    atr_last = _clean_float(atr_series.iloc[-1])
    atr14 = float(atr_last) if (atr_last is not None and atr_last > 0) else max(close_now * 0.005, 1e-4)

    # 1. RP & ORB Sweep (weight 2.0) — 15m both-side sweep + strict 1H close gate
    rp_strat = RPStrategy()
    rp_ctx = rp_strat.prepare_context(feat_df)
    rp_sigs = rp_strat.generate_signals(feat_df, context=rp_ctx)
    recent_rp = [s for s in rp_sigs if s.timestamp >= last_ts - 6 * bar_sec]
    pending_rp = (rp_ctx or {}).get("pending_status") if isinstance(rp_ctx, dict) else None
    if recent_rp:
        last_rp = recent_rp[-1]
        rp_vote = 1 if last_rp.side == "LONG" else -1
        rp_meta = getattr(last_rp, "metadata", None) or {}
        rp_detail = f"{last_rp.side} · 1H Confirm ({rp_meta.get('bias_tag', 'RP Sweep')})"
    elif isinstance(pending_rp, dict) and pending_rp.get("awaiting_1h_close"):
        rp_vote = 0
        rp_detail = f"15m {pending_rp.get('sweep_label', 'Sweep')} Marked · Awaiting 1H Close"
    else:
        last_row = feat_df.iloc[-1]
        if bool(last_row.get("bull_sweep", False)) and float(work["close"].iloc[-1]) > float(work["open"].iloc[-1]):
            rp_vote = 1
            rp_detail = "Bull Liquidity Sweep Reclaim"
        elif bool(last_row.get("bear_sweep", False)) and float(work["close"].iloc[-1]) < float(work["open"].iloc[-1]):
            rp_vote = -1
            rp_detail = "Bear Liquidity Sweep Reject"
        else:
            rp_vote = 0
            rp_detail = "No active post-14:00 IST RP sweep"

    # 1c. QHS Strategy (Two-Tier LuxAlgo TL + Liquidity + FVG/iFVG, weight 2.0)
    qhs_strat = QHSStrategy()
    qhs_sigs = qhs_strat.generate_signals(feat_df)
    recent_qhs = [s for s in qhs_sigs if s.timestamp >= last_ts - 8 * bar_sec]
    if recent_qhs:
        last_qhs = recent_qhs[-1]
        qhs_vote = 1 if last_qhs.side == "LONG" else -1
        qm = (getattr(last_qhs, "metadata", None) or {}).get("qhs_tier", "QHS")
        qhs_detail = f"{last_qhs.side} ({qm})"
    else:
        qhs_vote = 0
        qhs_detail = "Awaiting QHS TL Break + Liq/FVG Confluence"

    # 1b. Retracement Finder (Fib 0.50-0.705 + FVG + Internal Sweep, weight 2.0)
    rf_strat = RetracementFinderStrategy()
    rf_analyzed = rf_strat._analyze_setups(feat_df)
    rf_sigs = rf_analyzed.get("signals") or []
    rf_active = rf_analyzed.get("active_zones") or []
    recent_rf = [s for s in rf_sigs if s.timestamp >= last_ts - 6 * bar_sec]
    if recent_rf:
        last_rf = recent_rf[-1]
        rf_vote = 1 if last_rf.side == "LONG" else -1
        rf_meta = getattr(last_rf, "metadata", None) or {}
        ote_lbl = "OTE" if rf_meta.get("in_ote") else "Fib+FVG"
        rf_detail = f"{last_rf.side} ({ote_lbl} · {rf_meta.get('trigger_type', 'Confirmed')})"
    else:
        near_rf_bull = any(
            z.get("dir") == "BULL"
            and (_clean_float(z.get("poi_bot")) or 0.0) - 0.3 * atr14 <= close_now <= (_clean_float(z.get("poi_top")) or 0.0) + 0.5 * atr14
            for z in rf_active
        )
        near_rf_bear = any(
            z.get("dir") == "BEAR"
            and (_clean_float(z.get("poi_bot")) or 0.0) - 0.5 * atr14 <= close_now <= (_clean_float(z.get("poi_top")) or 0.0) + 0.3 * atr14
            for z in rf_active
        )
        if near_rf_bull and not near_rf_bear:
            rf_vote = 1
            rf_detail = "In Bull 0.50-0.705 Fib+FVG POI"
        elif near_rf_bear and not near_rf_bull:
            rf_vote = -1
            rf_detail = "In Bear 0.50-0.705 Fib+FVG POI"
        else:
            rf_vote = 0
            rf_detail = "No active Fib 0.50-0.705 + FVG sweep"

    # 2. LuxAlgo Trendlines with Breaks (weight 1.5)
    lux_tl = calc_lux_trendlines(work, length=14, slope_mult=1.0, calc_method="ATR", backpaint=False)
    tl_breaks = lux_tl.get("breaks") or []
    tl_latest = lux_tl.get("latest") or {}
    recent_tl_breaks = [b for b in tl_breaks if int(b["time"]) >= last_ts - 8 * bar_sec]
    if recent_tl_breaks:
        lb = recent_tl_breaks[-1]
        tl_vote = 1 if lb["side"] == "BULL_BREAK" else -1
        tl_detail = f"{'Bullish' if tl_vote > 0 else 'Bearish'} Break @ ${float(lb.get('line_price') or close_now):.2f}"
    elif int(tl_latest.get("upos") or 0) == 1 and int(tl_latest.get("dnos") or 0) == 0:
        tl_vote = 1
        tl_detail = "Holding above descending Upper TL"
    elif int(tl_latest.get("dnos") or 0) == 1 and int(tl_latest.get("upos") or 0) == 0:
        tl_vote = -1
        tl_detail = "Holding below ascending Lower TL"
    else:
        tl_vote = 0
        tl_detail = "Inside active LuxAlgo trendline channel"

    # 3. Brad Goh Market Structure (weight 1.5)
    bg_strat = BradGohStructureStrategy()
    bg_struct = bg_strat._analyze_structure(feat_df)
    bg_bias = int(bg_struct.get("trend_bias") or 0)
    bg_events = bg_struct.get("events") or []
    last_ev = bg_events[-1] if bg_events else None
    bg_vote = 1 if bg_bias > 0 else (-1 if bg_bias < 0 else 0)
    bg_phase = (bg_struct.get("phases") or ["Consolidation"])[-1]
    if last_ev:
        bg_detail = f"{last_ev['dir']} {last_ev['type']} · {bg_phase}"
    else:
        bg_detail = f"Structure {bg_phase}"

    # 4. Fair Value Gaps & Supply/Demand (weight 1.5)
    active_zones = bg_struct.get("active_zones") or []
    near_demand = any(
        z.get("dir") == "DEMAND"
        and (_clean_float(z.get("bottom")) or 0) - 0.5 * atr14 <= close_now <= (_clean_float(z.get("top")) or 0) + 1.0 * atr14
        for z in active_zones
    )
    near_supply = any(
        z.get("dir") == "SUPPLY"
        and (_clean_float(z.get("bottom")) or 0) - 1.0 * atr14 <= close_now <= (_clean_float(z.get("top")) or 0) + 0.5 * atr14
        for z in active_zones
    )
    recent_bull_fvg = bool(feat_df["bull_fvg"].iloc[-5:].any()) if "bull_fvg" in feat_df.columns else False
    recent_bear_fvg = bool(feat_df["bear_fvg"].iloc[-5:].any()) if "bear_fvg" in feat_df.columns else False

    if (near_demand and not near_supply) or (recent_bull_fvg and not recent_bear_fvg):
        fvg_sd_vote = 1
        fvg_sd_detail = "Demand Zone / Bull FVG Imbalance"
    elif (near_supply and not near_demand) or (recent_bear_fvg and not recent_bull_fvg):
        fvg_sd_vote = -1
        fvg_sd_detail = "Supply Zone / Bear FVG Imbalance"
    else:
        fvg_sd_vote = 0
        fvg_sd_detail = "Mid-range between Supply & Demand"

    # 5. EMA 20 / 50 / 200 & Session VWAP (weight 1.0)
    ema20 = _last_finite(calc_ema(work, 20)["values"])
    ema50 = _last_finite(calc_ema(work, 50)["values"])
    ema200 = _last_finite(calc_ema(work, 200)["values"])
    vwap_res = calc_vwap(work, show_bands=True)
    vwap_latest = _last_finite(vwap_res["vwap"])
    vwap_u1 = _last_finite(vwap_res["upper_1s"])
    vwap_l1 = _last_finite(vwap_res["lower_1s"])

    ma_score = 0
    if ema20 is not None:
        ma_score += 1 if close_now > ema20 else -1
    if ema20 is not None and ema50 is not None:
        ma_score += 1 if ema20 > ema50 else -1
    if ema200 is not None:
        ma_score += 1 if close_now > ema200 else -1
    if vwap_latest is not None:
        ma_score += 1 if close_now > vwap_latest else -1

    ema_vote = 1 if ma_score >= 2 else (-1 if ma_score <= -2 else 0)
    ema_detail = f"MA/VWAP Stack {ma_score:+d}/4 ({'Above' if ema_vote > 0 else 'Below' if ema_vote < 0 else 'Mixed'})"

    # 6. RSI (14) & Volume Spike (weight 1.0)
    rsi_res = calc_rsi(work, length=14, ma_length=14)
    rsi_now = _last_finite(rsi_res["rsi"])
    vol_res = calc_volume_pane(work, ma_length=20)
    vol_now = _last_finite(vol_res["volume"]) or 0.0
    vol_ma = _last_finite(vol_res["vol_ma"]) or 0.0
    rel_vol = (vol_now / vol_ma) if vol_ma > 1e-9 else 1.0
    candle_up = float(work["close"].iloc[-1]) >= float(work["open"].iloc[-1])

    rsi_vote = 0
    if rsi_now is not None:
        if (rsi_now >= 54.0 and (candle_up or rel_vol >= 1.15)) or (rsi_now <= 35.0 and candle_up and rel_vol >= 1.2):
            rsi_vote = 1
        elif (rsi_now <= 46.0 and ((not candle_up) or rel_vol >= 1.15)) or (rsi_now >= 65.0 and (not candle_up) and rel_vol >= 1.2):
            rsi_vote = -1
    rsi_detail = f"RSI {rsi_now:.1f} · Vol {rel_vol:.2f}x" if rsi_now is not None else f"Vol {rel_vol:.2f}x"

    # 7. High-Confluence Candlestick Patterns (weight 1.0)
    pat_res = detect_candlestick_patterns(work, high_confluence=True, min_rel_volume=1.20)
    recent_pats = [ev for ev in (pat_res.get("events") or []) if int(ev["time"]) >= last_ts - 6 * bar_sec]
    if recent_pats:
        lp = recent_pats[-1]
        pat_vote = 1 if lp["bias"] == "BULLISH" else (-1 if lp["bias"] == "BEARISH" else 0)
        pat_detail = f"{lp['name']} ({lp['code']})"
    else:
        pat_vote = 0
        pat_detail = "No recent HC candle pattern"

    # 8. 6 High-Edge Non-Redundant Indicators & TimesFM Range Cone
    kalman_res = calc_kalman_supertrend(work, atr_length=14, multiplier=2.5)
    kal_dir = int((kalman_res.get("latest") or {}).get("direction") or 0)
    kal_line_val = _clean_float((kalman_res.get("latest") or {}).get("line"))
    kal_vote = 1 if kal_dir > 0 else (-1 if kal_dir < 0 else 0)
    kal_detail = f"Kalman ST {'Bullish' if kal_vote > 0 else 'Bearish'} (${kal_line_val:.2f})" if kal_line_val else "Kalman SuperTrend Flat"

    sqz_res = calc_squeeze_momentum(work, length=20, bb_mult=2.0, kc_mult=1.5)
    sqz_lat = sqz_res.get("latest") or {}
    sqz_hist = _clean_float(sqz_lat.get("histogram")) or 0.0
    wt_res = calc_wavetrend(work, n1=10, n2=21)
    wt_lat = wt_res.get("latest") or {}
    wt1_v = _clean_float(wt_lat.get("wt1")) or 0.0
    wt2_v = _clean_float(wt_lat.get("wt2")) or 0.0
    wt_cross = wt_lat.get("cross") or {}
    wt_div = wt_lat.get("divergence") or {}
    sqz_wt_score = (1 if sqz_hist > 0 else (-1 if sqz_hist < 0 else 0)) + (1 if wt1_v > wt2_v and wt1_v < 53 else (-1 if wt1_v < wt2_v and wt1_v > -53 else 0))
    if wt_cross.get("side") == "BULL_CROSS" or wt_div.get("side") == "BULL_DIV":
        sqz_wt_score += 1
    elif wt_cross.get("side") == "BEAR_CROSS" or wt_div.get("side") == "BEAR_DIV":
        sqz_wt_score -= 1
    sqz_wt_vote = 1 if sqz_wt_score > 0 else (-1 if sqz_wt_score < 0 else 0)
    sqz_wt_detail = f"{sqz_lat.get('state', 'NO_SQZ')} · WT1 {wt1_v:.1f}"

    of_res = calc_orderflow_sr(work, bins=20, lookback=120, absorption_mult=1.3)
    of_shelves = of_res.get("shelves") or []
    of_top = (of_res.get("latest") or {}).get("top_absorption_shelf")
    knn_res = calc_knn_grader(work, k=15, forward_bars=8)
    knn_lat = knn_res.get("latest") or {}
    knn_grade = int(knn_lat.get("grade") or 2)
    knn_bull_wr = float(knn_lat.get("bull_win_pct") or 50.0)
    knn_bear_wr = float(knn_lat.get("bear_win_pct") or 50.0)
    of_knn_vote = 0
    if knn_grade >= 3 and knn_bull_wr >= knn_bear_wr + 6.0:
        of_knn_vote = 1
    elif knn_grade >= 3 and knn_bear_wr >= knn_bull_wr + 6.0:
        of_knn_vote = -1
    elif of_top and of_top.get("absorption"):
        of_knn_vote = 1 if of_top.get("absorption_side") == "BUY_ABSORPTION" else -1
    of_knn_detail = f"kNN G{knn_grade}/4 ({max(knn_bull_wr, knn_bear_wr):.0f}% WR)" + (f" · {of_top['delta_ratio']:.1f}x Abs" if of_top else "")

    orb_map_res = calc_orb_hit_map(work, orb_minutes=15)
    cone_res = forecast_range_cone(work, resolution=resolution, horizon=12, use_timesfm=True)

    # 8b. Whale & Crowd Psychology Engine (weight 2.0)
    sup_zones = [z for z in active_zones if z.get("dir") == "SUPPLY"]
    dem_zones = [z for z in active_zones if z.get("dir") == "DEMAND"]
    feat_for_whale = work.copy()
    for col in ("atr_14", "pdh", "pdl", "asia_high", "asia_low", "swing_high_20", "swing_low_20"):
        if col in feat_df.columns and len(feat_df) == len(feat_for_whale):
            feat_for_whale[col] = feat_df[col].to_numpy()
    whale_res = analyze_whale_psychology(
        feat_for_whale,
        symbol=symbol,
        ticker=ticker,
        supply_zones=sup_zones,
        demand_zones=dem_zones,
    )
    whale_vote = int(whale_res.get("vote") or 0)
    whale_sig_lbl = str(whale_res.get("signal_label") or "Neutral")
    whale_detail = str(whale_res.get("detail") or "Balanced Flow")

    # 9. Red Folder News Volatility Guard
    is_danger = bool(news.get("is_danger_window"))
    active_danger = news.get("active_danger_event")
    next_ev = news.get("next_event")
    if is_danger and active_danger:
        news_status_lbl = "Danger (-30% Confidence)"
        news_detail = f"±15m Guard Active: {active_danger['currency']} {active_danger['title']}"
    elif next_ev and float(next_ev.get("minutes_until", 999)) <= 120.0:
        news_status_lbl = "Caution (<2h)"
        news_detail = f"{next_ev['currency']} {next_ev['title']} in {int(round(float(next_ev['minutes_until'])))}m"
    else:
        news_status_lbl = "Clear"
        news_detail = "No USD Red Folder event within ±15m"

    votes: List[Dict[str, Any]] = [
        {"name": "RP & ORB Sweep", "weight": 2.0, "vote": rp_vote, "signal_label": _bias_to_vote_label(rp_vote), "detail": rp_detail},
        {"name": "QHS Strategy (TL + Liq + FVG)", "weight": 2.0, "vote": qhs_vote, "signal_label": _bias_to_vote_label(qhs_vote), "detail": qhs_detail},
        {"name": "Retracement Finder (Fib OTE + FVG)", "weight": 2.0, "vote": rf_vote, "signal_label": _bias_to_vote_label(rf_vote), "detail": rf_detail},
        {"name": "Whale Psychology", "weight": 2.0, "vote": whale_vote, "signal_label": whale_sig_lbl, "detail": whale_detail},
        {"name": "LuxAlgo Trendline Break", "weight": 1.5, "vote": tl_vote, "signal_label": _bias_to_vote_label(tl_vote), "detail": tl_detail},
        {"name": "Brad Goh Market Structure", "weight": 1.5, "vote": bg_vote, "signal_label": _bias_to_vote_label(bg_vote), "detail": bg_detail},
        {"name": "FVG & Supply/Demand", "weight": 1.5, "vote": fvg_sd_vote, "signal_label": _bias_to_vote_label(fvg_sd_vote), "detail": fvg_sd_detail},
        {"name": "Kalman SuperTrend", "weight": 1.5, "vote": kal_vote, "signal_label": _bias_to_vote_label(kal_vote), "detail": kal_detail},
        {"name": "EMA 20/50/200 & VWAP", "weight": 1.0, "vote": ema_vote, "signal_label": _bias_to_vote_label(ema_vote), "detail": ema_detail},
        {"name": "RSI (14) & Volume Spike", "weight": 1.0, "vote": rsi_vote, "signal_label": _bias_to_vote_label(rsi_vote), "detail": rsi_detail},
        {"name": "HC Candlestick Patterns", "weight": 1.0, "vote": pat_vote, "signal_label": _bias_to_vote_label(pat_vote), "detail": pat_detail},
        {"name": "Squeeze & WaveTrend", "weight": 1.0, "vote": sqz_wt_vote, "signal_label": _bias_to_vote_label(sqz_wt_vote), "detail": sqz_wt_detail},
        {"name": "OrderFlow S/R & kNN Grade", "weight": 1.0, "vote": of_knn_vote, "signal_label": _bias_to_vote_label(of_knn_vote), "detail": of_knn_detail},
    ]

    total_w = sum(float(v["weight"]) for v in votes)
    bull_w = sum(float(v["weight"]) for v in votes if v["vote"] > 0)
    bear_w = sum(float(v["weight"]) for v in votes if v["vote"] < 0)

    penalty_frac = 0.30 if is_danger else 0.0
    eff_bull_w = bull_w * (1.0 - penalty_frac)
    eff_bear_w = bear_w * (1.0 - penalty_frac)

    bullish_prob = round((eff_bull_w / total_w) * 100.0, 1) if total_w > 0 else 0.0
    bearish_prob = round((eff_bear_w / total_w) * 100.0, 1) if total_w > 0 else 0.0
    neutral_prob = round(max(0.0, 100.0 - bullish_prob - bearish_prob), 1)

    if bullish_prob >= 68.0 and bullish_prob > bearish_prob + 10.0:
        dominant_bias = "STRONG BUY"
    elif bullish_prob >= 50.0 and bullish_prob > bearish_prob + 10.0:
        dominant_bias = "BUY"
    elif bearish_prob >= 68.0 and bearish_prob > bullish_prob + 10.0:
        dominant_bias = "STRONG SELL"
    elif bearish_prob >= 50.0 and bearish_prob > bullish_prob + 10.0:
        dominant_bias = "SELL"
    else:
        dominant_bias = "NEUTRAL / CHOP"

    bull_names = [v["name"] for v in votes if v["vote"] > 0]
    bear_names = [v["name"] for v in votes if v["vote"] < 0]
    neut_names = [v["name"] for v in votes if v["vote"] == 0]

    if "BUY" in dominant_bias:
        agreeing_indicators = bull_names
        disagreeing_indicators = bear_names
    elif "SELL" in dominant_bias:
        agreeing_indicators = bear_names
        disagreeing_indicators = bull_names
    else:
        agreeing_indicators = neut_names
        disagreeing_indicators = bull_names + bear_names

    votes_with_guard = list(votes) + [
        {
            "name": "Red Folder News Guard",
            "weight": 0.0,
            "vote": 0,
            "signal_label": news_status_lbl,
            "detail": news_detail,
        }
    ]

    # Cluster Price Levels within 0.3 * ATR(14)
    lux_sess = calc_lux_sessions(work, show_midpoints=True)
    piv_res = calc_pivots(work)
    raw_levels = collect_confluence_price_levels(
        close_now=close_now,
        atr14=atr14,
        df_feat=feat_df,
        lux_tl=lux_tl,
        lux_sess=lux_sess,
        bg_struct=bg_struct,
        rp_ctx=rp_ctx,
        rp_signals=rp_sigs,
        ema20=ema20,
        ema50=ema50,
        ema200=ema200,
        vwap_latest=vwap_latest,
        vwap_u1=vwap_u1,
        vwap_l1=vwap_l1,
        piv_latest=piv_res.get("latest") or {},
        rf_active_zones=rf_active,
        rf_signals=rf_sigs,
        of_shelves=of_shelves,
        kalman_line=kal_line_val,
        whale_data=whale_res,
    )
    clustered = cluster_confluence_levels(raw_levels, close_now=close_now, atr14=atr14, atr_cluster_mult=0.30)

    dem_zones = [z for z in active_zones if z.get("dir") == "DEMAND"]
    sup_zones = [z for z in active_zones if z.get("dir") == "SUPPLY"]
    dem_tuple = (
        (float(dem_zones[-1]["bottom"]), float(dem_zones[-1]["top"]))
        if dem_zones
        else None
    )
    sup_tuple = (
        (float(sup_zones[-1]["bottom"]), float(sup_zones[-1]["top"]))
        if sup_zones
        else None
    )
    sw_hi_val = _clean_float(feat_df["swing_high_20"].iloc[-1]) if "swing_high_20" in feat_df.columns else None
    sw_lo_val = _clean_float(feat_df["swing_low_20"].iloc[-1]) if "swing_low_20" in feat_df.columns else None
    eq_pd = (
        0.5 * (float(sw_hi_val) + float(sw_lo_val))
        if (sw_hi_val is not None and sw_lo_val is not None and sw_hi_val > sw_lo_val)
        else None
    )
    adaptive_concept = evaluate_adaptive_concept_snapshot(
        feat_df,
        equilibrium=eq_pd,
        demand_zone=dem_tuple,
        supply_zone=sup_tuple,
        threshold_pct=72.0,
    )

    return {
        "symbol": str(symbol).upper(),
        "resolution": str(resolution),
        "strategy": str(strategy),
        "timestamp": last_ts,
        "close": round(close_now, 4),
        "atr_14": round(atr14, 4),
        "bullish_prob": bullish_prob,
        "bearish_prob": bearish_prob,
        "neutral_prob": neutral_prob,
        "dominant_bias": dominant_bias,
        "agree_count": len(agreeing_indicators),
        "total_votes": len(votes_with_guard),
        "directional_votes": len(votes),
        "agreeing_indicators": agreeing_indicators,
        "disagreeing_indicators": disagreeing_indicators,
        "neutral_indicators": neut_names,
        "votes": votes_with_guard,
        "whale_psychology": whale_res,
        "adaptive_concept": adaptive_concept,
        "cluster_tolerance": clustered["tolerance"],
        "confluence_zones": clustered["zones"],
        "high_probability_zones": clustered["high_probability_zones"],
        "top_upside_rejection": clustered["top_upside_rejection"],
        "top_downside_bounce": clustered["top_downside_bounce"],
        "knn_grader": knn_lat,
        "orb_hit_map": orb_map_res,
        "timesfm_cone": cone_res,
        "news_guard": {
            "is_danger_window": is_danger,
            "penalty_pct": round(penalty_frac * 100.0, 1),
            "status_label": news_status_lbl,
            "active_danger_event": active_danger,
            "next_event": next_ev,
            "source_status": news.get("source_status", "OFFLINE_FALLBACK"),
        },
    }
