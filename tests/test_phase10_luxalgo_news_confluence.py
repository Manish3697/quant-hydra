"""
Quant Hydra — Phase 10 Verification Suite
=========================================
Tests all 4 upgrades:
  1. LuxAlgo Trendlines with Breaks (ATR/Stdev/Linreg, non-repainting causality, 'B' break events)
     & LuxAlgo Sessions (Sydney/Tokyo/London/NY IST range boxes, midpoints, zero NaN)
  2. Upgraded RP Strategy (`core/strategies/rp_strategy.py`): 1H/4H HTF bias WITH-TREND/COUNTER-TREND
     risk scaling, post-14:00 IST gate + Asian Range Reference, 15m Body-Close BOS + Vol/FVG,
     `rp_invalid_sl`, `entry_zone`, and `opposing_liquidity_tp`
  3. Forex Factory Red Folder News Calendar (`backend/news_calendar.py`): 60-min cache hit,
     High-impact filtering, IST (UTC+5:30) conversion, ±15m danger window, offline fallback
  4. Unified Confluence & Probability Engine (`backend/confluence_engine.py`): 8-module voting,
     0.3*ATR level clustering (>=3 High Probability Zones), News -30% volatility penalty,
     Pattern decluttering (`confluence_zone_only`), and FastAPI route contracts
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.candlestick_patterns import detect_candlestick_patterns
from backend.confluence_engine import cluster_confluence_levels, evaluate_confluence
from backend.indicators import (
    INDICATOR_CATALOG,
    calc_lux_sessions,
    calc_lux_trendlines,
    compute_indicators_payload,
)
from backend.news_calendar import get_red_folder_calendar, reset_news_cache
from core.features import compute_features
from core.storage import load_candles
from core.strategies.rp_strategy import RPStrategy


def _make_synthetic_df(n: int = 120, start_ts: int = 1_701_388_800, step: int = 900) -> pd.DataFrame:
    ts = np.arange(start_ts, start_ts + n * step, step, dtype=np.int64)
    base = 2000.0 + np.sin(np.linspace(0, 6 * np.pi, n)) * 20.0
    opens = base.copy()
    closes = base + 1.5
    highs = np.maximum(opens, closes) + 4.0
    lows = np.minimum(opens, closes) - 4.0
    vols = np.full(n, 1000.0)
    return pd.DataFrame(
        {"timestamp": ts, "open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(ts, name="timestamp"),
    )


# ---------------------------------------------------------------------------
# TASK 1: LuxAlgo Trendlines with Breaks & Sessions
# ---------------------------------------------------------------------------

def test_luxalgo_trendlines_with_breaks_and_causality():
    df = _make_synthetic_df(160)
    # Construct clear Pivot High around bar 30 then breakout around bar 65
    df.iloc[30, df.columns.get_loc("high")] = 2075.0
    df.iloc[30, df.columns.get_loc("close")] = 2060.0
    df.iloc[65:75, df.columns.get_loc("close")] = 2085.0
    df.iloc[65:75, df.columns.get_loc("high")] = 2090.0

    # Construct clear Pivot Low around bar 90 then breakdown around bar 130
    df.iloc[90, df.columns.get_loc("low")] = 1920.0
    df.iloc[90, df.columns.get_loc("close")] = 1935.0
    df.iloc[130:145, df.columns.get_loc("close")] = 1910.0
    df.iloc[130:145, df.columns.get_loc("low")] = 1905.0

    for method in ("ATR", "Stdev", "Linreg"):
        res = calc_lux_trendlines(df, length=10, slope_mult=1.0, calc_method=method, backpaint=False)
        assert len(res["upper"]) == len(df)
        assert len(res["lower"]) == len(df)
        assert len(res["breaks"]) >= 1
        sides = {b["side"] for b in res["breaks"]}
        assert "BULL_BREAK" in sides or "BEAR_BREAK" in sides
        json.dumps(res, allow_nan=False)

    # Non-repainting check (`backpaint=False`): future bars cannot alter earlier output
    res_full = calc_lux_trendlines(df, length=10, slope_mult=1.0, calc_method="ATR", backpaint=False)
    res_trim = calc_lux_trendlines(df.iloc[:-15], length=10, slope_mult=1.0, calc_method="ATR", backpaint=False)
    assert res_full["upper"][:-15] == res_trim["upper"]
    assert res_full["lower"][:-15] == res_trim["lower"]


def test_luxalgo_sessions_ist_windows():
    # Cover 3 full days of 15m bars -> all 4 sessions (Sydney, Tokyo, London, New York) appear
    df = _make_synthetic_df(n=288, start_ts=1_701_388_800, step=900)
    res = calc_lux_sessions(df, show_midpoints=True)
    names = {s["name"] for s in res["sessions"]}
    assert names == {"Sydney", "Tokyo", "London", "New York"}
    for box in res["sessions"]:
        assert box["high"] >= box["mid"] >= box["low"]
        assert box["t_end"] >= box["t_start"]
    json.dumps(res, allow_nan=False)

    # Catalog & unified payload check
    cat_ids = {item["id"] for item in INDICATOR_CATALOG}
    assert {"lux_trendlines", "lux_sessions"}.issubset(cat_ids)
    payload = compute_indicators_payload(df, [{"id": "lux_trendlines"}, {"id": "lux_sessions"}])
    assert "lux_trendlines" in payload["indicators"]
    assert "lux_sessions" in payload["indicators"]
    json.dumps(payload, allow_nan=False)


# ---------------------------------------------------------------------------
# TASK 2: Upgraded RP Strategy (HTF Bias + Post-14:00 IST + Body BOS)
# ---------------------------------------------------------------------------

def test_upgraded_rp_strategy_rules_and_metadata():
    # Start 2026-11-30 00:00 UTC (= 05:30 IST), 160 bars @ 15m covers > 40 hours cleanly
    start_ts = int(datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc).timestamp())
    n = 160
    ts = np.arange(start_ts, start_ts + n * 900, 900, dtype=np.int64)
    opens = np.full(n, 2000.0)
    highs = np.full(n, 2005.0)
    lows = np.full(n, 1995.0)
    closes = np.full(n, 2001.0)
    vols = np.full(n, 1000.0)

    # Smooth uptrend first 60 bars so EMA50 & 1H/4H settle below ~2020
    for i in range(n):
        drift = 0.4 * i
        opens[i] += drift
        highs[i] += drift
        lows[i] += drift
        closes[i] += drift

    # Find a bar at 15:00 IST (= 09:30 UTC) and morning bar 14 (pre-14:00 IST)
    lows[14] = opens[14] - 25.0
    closes[15] = highs[14] + 8.0
    opens[15] = lows[14] + 4.0
    vols[15] = 2500.0

    ist_tz = timezone(timedelta(hours=5, minutes=30))
    # post14_idx opens at 16:00 IST (= 10:30 UTC, intermediate 15m bar);
    # h1_confirm_i = post14_idx + 1 opens at 16:15 IST (= 10:45 UTC) and closes at 11:00 UTC (completing 1H candle).
    post14_idx = next(i for i in range(70, n - 4) if datetime.fromtimestamp(int(ts[i]), tz=ist_tz).hour == 16)
    # Sweep bar at post14_idx - 1 (15m RP Low dip below 20-bar low), intermediate 15m close at post14_idx,
    # and confirmed 1H bullish body-close at h1_confirm_i
    sweep_i = post14_idx - 1
    lows[sweep_i] = float(np.min(lows[sweep_i - 20 : sweep_i])) - 12.0
    closes[sweep_i] = opens[sweep_i] - 3.0
    highs[sweep_i] = opens[sweep_i] + 1.0

    bos_i = post14_idx
    opens[bos_i] = closes[sweep_i]
    closes[bos_i] = float(max(highs[sweep_i], opens[sweep_i - 1], closes[sweep_i - 1])) + 4.0
    highs[bos_i] = closes[bos_i] + 1.0
    lows[bos_i] = opens[bos_i] - 1.0
    vols[bos_i] = 2200.0  # > 1.2x MA

    h1_confirm_i = post14_idx + 1
    opens[h1_confirm_i] = closes[bos_i]
    closes[h1_confirm_i] = float(max(highs[sweep_i], closes[bos_i])) + 5.0
    highs[h1_confirm_i] = closes[h1_confirm_i] + 1.0
    lows[h1_confirm_i] = opens[h1_confirm_i] - 1.0
    vols[h1_confirm_i] = 2400.0  # > 1.2x MA

    df = pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": vols},
        index=pd.Index(ts, name="timestamp"),
    )
    df_feat = compute_features(df)
    assert "h4_bias" in df_feat.columns

    # Force aligned HTF bullish on intermediate & 1H confirm bar
    df_feat_bull = df_feat.copy()
    df_feat_bull.loc[ts[bos_i], "h1_bias"] = "BULLISH"
    df_feat_bull.loc[ts[bos_i], "h4_bias"] = "BULLISH"
    df_feat_bull.loc[ts[h1_confirm_i], "h1_bias"] = "BULLISH"
    df_feat_bull.loc[ts[h1_confirm_i], "h4_bias"] = "BULLISH"

    rp = RPStrategy()
    # 1. Sub-1H slice ending on intermediate 15m bar bos_i MUST NOT enter before 1H close
    df_sub1h = df_feat_bull.iloc[: bos_i + 1]
    assert [s for s in rp.generate_signals(df_sub1h) if s.timestamp == int(ts[bos_i])] == []
    sub_ov = rp.get_chart_overlays(df_sub1h)
    assert sub_ov.get("status", {}).get("awaiting_1h_close") is True

    # 2. Full series confirms strictly on completed 1H candle close bar h1_confirm_i
    sigs_bull = rp.generate_signals(df_feat_bull)
    assert all(datetime.fromtimestamp(s.timestamp, tz=ist_tz).hour >= 14 for s in sigs_bull)
    target_sig = [s for s in sigs_bull if s.timestamp == int(ts[h1_confirm_i])]
    assert len(target_sig) == 1
    s0 = target_sig[0]
    assert s0.side == "LONG"
    assert s0.metadata is not None
    assert s0.metadata["bias_tag"] == "WITH-TREND (1.0x Risk)"
    assert s0.metadata["risk_multiplier"] == 1.0
    assert s0.metadata["rp_invalid_sl"] < s0.metadata["rp_low_extreme"] < s0.entry_price
    assert len(s0.metadata["entry_zone"]) == 2
    assert s0.metadata["opposing_liquidity_tp"] > s0.entry_price

    # Flip 4H/1H to BEARISH -> must downgrade tag to COUNTER-TREND (0.5x Risk)
    df_feat_ct = df_feat.copy()
    df_feat_ct.loc[ts[h1_confirm_i], "h1_bias"] = "BEARISH"
    df_feat_ct.loc[ts[h1_confirm_i], "h4_bias"] = "BEARISH"
    sigs_ct = [s for s in rp.generate_signals(df_feat_ct) if s.timestamp == int(ts[h1_confirm_i])]
    assert len(sigs_ct) == 1
    assert sigs_ct[0].metadata["bias_tag"] == "COUNTER-TREND (0.5x Risk)"
    assert sigs_ct[0].metadata["risk_multiplier"] == 0.5

    overlays = rp.get_chart_overlays(df_feat_bull)
    zone_labels = [z["label"] for z in overlays["zones"]]
    marker_texts = [m["text"] for m in overlays["markers"]]
    assert any("Asian Range Reference" in lbl for lbl in zone_labels)
    assert any("RP Low" in txt for txt in marker_texts)


# ---------------------------------------------------------------------------
# TASK 3: Forex Factory Red Folder Calendar
# ---------------------------------------------------------------------------

def test_red_folder_news_calendar_caching_ist_and_fallback(tmp_path):
    reset_news_cache()
    # Event at 2026-12-01T08:30:00-05:00 (= 13:30 UTC = 19:00:00 IST)
    sample_feed = [
        {
            "title": "CPI m/m",
            "country": "USD",
            "date": "2026-12-01T08:30:00-05:00",
            "impact": "High",
            "forecast": "0.3%",
            "previous": "0.2%",
        },
        {
            "title": "Minor PMI",
            "country": "USD",
            "date": "2026-12-01T10:00:00-05:00",
            "impact": "Medium",
            "forecast": "51.0",
            "previous": "50.5",
        },
        {
            "title": "ECB Rate Decision",
            "country": "EUR",
            "date": "2026-12-03T08:15:00-05:00",
            "impact": "High",
            "forecast": "3.00%",
            "previous": "3.25%",
        },
    ]
    calls = {"n": 0}
    def fake_fetch():
        calls["n"] += 1
        return sample_feed

    cache_file = tmp_path / "ff_cache.json"
    ev_utc_ts = int(datetime(2026, 12, 1, 13, 30, tzinfo=timezone.utc).timestamp())

    # 1) Live fetch 30 mins before release -> outside ±15m danger window
    res1 = get_red_folder_calendar(
        currencies=["USD"],
        now_ts=ev_utc_ts - 1800,
        cache_path=cache_file,
        fetcher=fake_fetch,
    )
    assert calls["n"] == 1
    assert res1["source_status"] == "LIVE"
    assert res1["count"] == 1  # excludes Medium PMI and EUR ECB when currencies=["USD"]
    ev0 = res1["week_events"][0]
    assert ev0["ist_time_label"] == "19:00 IST"
    assert ev0["minutes_until"] == 30.0
    assert res1["is_danger_window"] is False
    json.dumps(res1, allow_nan=False)

    # 2) Repeat 20 mins later (10m before release, within 60-min cache) -> hits cache & triggers ±15m danger
    res2 = get_red_folder_calendar(
        currencies=["USD", "EUR"],
        now_ts=ev_utc_ts - 600,
        cache_path=cache_file,
        fetcher=fake_fetch,
    )
    assert calls["n"] == 1
    assert res2["source_status"] == "CACHED"
    assert res2["count"] == 2
    assert res2["is_danger_window"] is True

    # 3) Network failure with stale cache still serves STALE_CACHE_FALLBACK cleanly
    def broken_fetch():
        raise RuntimeError("Rate limit 429")

    res_stale = get_red_folder_calendar(
        currencies=["USD"],
        now_ts=ev_utc_ts + 5000,
        cache_path=cache_file,
        fetcher=broken_fetch,
    )
    assert res_stale["source_status"] == "STALE_CACHE_FALLBACK"
    assert res_stale["count"] == 1

    # 4) Network failure with empty cache degrades cleanly to OFFLINE_FALLBACK
    res_offline = get_red_folder_calendar(
        currencies=["USD"],
        now_ts=ev_utc_ts,
        cache_path=tmp_path / "missing_cache.json",
        fetcher=broken_fetch,
    )
    assert res_offline["source_status"] == "OFFLINE_FALLBACK"
    assert res_offline["count"] == 0
    json.dumps(res_offline, allow_nan=False)


# ---------------------------------------------------------------------------
# TASK 4: Unified Confluence & Probability Engine + Label Declutter
# ---------------------------------------------------------------------------

def test_confluence_engine_probability_clustering_and_declutter():
    df_eth = load_candles("ETHUSD", "15m").iloc[-350:]
    close_now = float(df_eth["close"].iloc[-1])
    ev_ts = int(df_eth.index[-1]) + 300  # 5m from now

    safe_news = get_red_folder_calendar(
        currencies=["USD"],
        now_ts=int(df_eth.index[-1]),
        raw_events_override=[],
    )
    danger_news = {
        **safe_news,
        "is_danger_window": True,
        "active_danger_event": {
            "id": "usd_cpi",
            "title": "CPI m/m",
            "currency": "USD",
            "impact": "High",
            "timestamp": ev_ts,
            "ist_datetime": "",
            "ist_day": "Tue",
            "ist_time_label": "19:00 IST",
            "forecast": "0.3%",
            "previous": "0.2%",
            "minutes_until": 5.0,
            "is_danger_window": True,
        },
    }

    conf_safe = evaluate_confluence("ETHUSD", df_eth, news_payload=safe_news)
    assert conf_safe["bullish_prob"] + conf_safe["bearish_prob"] + conf_safe["neutral_prob"] == pytest.approx(100.0, abs=0.25)
    assert conf_safe["total_votes"] == 14
    assert conf_safe["news_guard"]["is_danger_window"] is False
    json.dumps(conf_safe, allow_nan=False)

    # Red Folder danger window shifts directional confidence toward Neutral (-30%)
    conf_danger = evaluate_confluence("ETHUSD", df_eth, news_payload=danger_news)
    assert conf_danger["news_guard"]["is_danger_window"] is True
    assert conf_danger["news_guard"]["penalty_pct"] == 30.0
    if conf_safe["bullish_prob"] + conf_safe["bearish_prob"] > 0:
        assert (conf_danger["bullish_prob"] + conf_danger["bearish_prob"]) < (
            conf_safe["bullish_prob"] + conf_safe["bearish_prob"]
        )

    # Verify 0.3 * ATR clustering creates >=3 high-probability reaction zone cleanly
    levels = [
        {"tag": "EMA 200", "price": 2050.0, "bias": "BEARISH"},
        {"tag": "London High", "price": 2052.0, "bias": "BEARISH"},
        {"tag": "Brad Goh Supply", "price": 2054.0, "bias": "BEARISH"},
        {"tag": "Sydney Low", "price": 1950.0, "bias": "BULLISH"},
        {"tag": "VWAP -1σ", "price": 1951.5, "bias": "BULLISH"},
        {"tag": "Pivot S1", "price": 1953.0, "bias": "BULLISH"},
    ]
    clustered = cluster_confluence_levels(levels, close_now=2000.0, atr14=20.0, atr_cluster_mult=0.30)
    assert clustered["top_upside_rejection"] is not None
    assert clustered["top_upside_rejection"]["signal_count"] == 3
    assert clustered["top_upside_rejection"]["is_high_probability"] is True
    assert clustered["top_downside_bounce"] is not None
    assert clustered["top_downside_bounce"]["signal_count"] == 3

    # Pattern decluttering strictly <= high-confluence raw count
    pats_hc = detect_candlestick_patterns(df_eth, high_confluence=True, confluence_zone_only=False)
    pats_decluttered = detect_candlestick_patterns(
        df_eth,
        high_confluence=True,
        confluence_zone_only=True,
        extra_zone_bounds=[(z["low"], z["high"]) for z in conf_safe["high_probability_zones"]],
    )
    assert pats_decluttered["total_detected"] <= pats_hc["total_detected"]


@pytest.mark.asyncio
async def test_phase10_fastapi_endpoints():
    from api.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_ind = await client.post(
            "/api/indicators/compute",
            json={
                "symbol": "ETHUSD",
                "resolution": "15m",
                "count": 250,
                "indicators": [
                    {"id": "lux_trendlines", "params": {"length": 14, "slope_mult": 1.0, "calc_method": "ATR", "backpaint": False}},
                    {"id": "lux_sessions", "params": {"show_midpoints": True}},
                ],
            },
        )
        assert r_ind.status_code == 200
        ind_json = r_ind.json()
        assert "lux_trendlines" in ind_json["indicators"]
        assert "lux_sessions" in ind_json["indicators"]

        r_news = await client.get("/api/news/red-folder?currencies=USD")
        assert r_news.status_code == 200
        news_json = r_news.json()
        assert "week_events" in news_json
        assert "is_danger_window" in news_json

        r_conf = await client.get("/api/confluence/ETHUSD?resolution=15m&strategy=rp-strategy")
        assert r_conf.status_code == 200
        conf_json = r_conf.json()
        assert conf_json["bullish_prob"] + conf_json["bearish_prob"] + conf_json["neutral_prob"] == pytest.approx(100.0, abs=0.25)
        assert "confluence_zones" in conf_json
        assert "votes" in conf_json and len(conf_json["votes"]) == 14

        r_pat = await client.get("/api/patterns/ETHUSD?resolution=15m&confluence_zone_only=true")
        assert r_pat.status_code == 200
        assert r_pat.json()["confluence_zone_only"] is True

        r_sig = await client.get("/api/signals/ETHUSD?resolution=15m&strategy=rp-strategy")
        assert r_sig.status_code == 200
        assert "h4_bias" in r_sig.json()["latest_features"]
