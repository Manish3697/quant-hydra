"""
Quant Hydra — backend/daily_report.py
=======================================
24-Hour Quantitative Daily Brief Aggregator, HTML Formatter, and 08:00 AM IST Scheduler.

Queries the past 24 hours across SQLite tables (`decision_memory`, `trade_journal`,
`backtest_activity_log`, `live_signal_log`, `shadow_research_log`,
`strategy_evolution_runs`, `ai_agent_upgrades`, `overnight_tournaments`,
`chart_alerts`, `ticker_snapshots`) and Parquet vault (`data/*.parquet`) to build:
  1. Overall Backtest & Live Signal Metrics (`TP Hits ✅`, `SL Hits ❌`, `Win Rate %`, `Net R`)
  2. Strategy-by-Strategy TP vs. SL Breakdown with plain-English root causes
  3. AI Strategy Lab Activity (strategies tested, candle count, `v1 -> v2` upgrades applied)
  4. Data Sync Health + 1–2 simple actionable improvement tips
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from backend.telegram_notifier import (
    TelegramNotifier,
    clean_plain_english,
    escape_html,
    humanize_strategy_name,
)
from core.config import cfg

logger = logging.getLogger(__name__)

IST_TZ = timezone(timedelta(hours=5, minutes=30))
TRACKED_SYMBOLS: Tuple[str, ...] = ("ETHUSD", "BTCUSD", "XAUTUSD", "SOLUSD", "ZECUSD", "XRPUSD")
TRACKED_RESOLUTIONS: Tuple[str, ...] = ("15m", "1h", "1d")

_SL_CAUSE_LABELS: Dict[str, str] = {
    "SL_TOO_TIGHT": "SL Too Tight",
    "COUNTER_TREND_FIGHT": "Counter-Trend SL",
    "ASIAN_CHOP_TRAP": "Asian Chop SL",
    "CHASING_EXTENDED_MOVE": "Chasing Extended Move SL",
    "OVEREXTENDED_TP": "TP Too Far",
    "NEWS_VOLATILITY_SPIKE": "News Spike SL",
    "SWEPT_AT_ROUND_NUMBER": "Swept at Round Number SL",
    "ENTERED_BEFORE_INDUCEMENT_SWEEP": "Pre-Sweep Inducement SL",
    "FUNDING_SQUEEZE_TRAP": "Funding Squeeze SL",
    "NORMAL_VARIANCE_SL": "Normal Variance SL",
}


def _default_db_path(db_path: Optional[Path] = None) -> Path:
    return Path(db_path) if db_path is not None else Path(cfg["data"]["sqlite_db"])


def _default_data_dir(data_dir: Optional[Path] = None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    return Path(cfg["data"]["parquet_dir"]).parent


def _ensure_report_tables(db_file: Path) -> None:
    db_file.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_file) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS backtest_activity_log (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol           TEXT NOT NULL,
                resolution       TEXT NOT NULL,
                strategy         TEXT NOT NULL,
                total_trades     INTEGER NOT NULL DEFAULT 0,
                tp_hits          INTEGER NOT NULL DEFAULT 0,
                sl_hits          INTEGER NOT NULL DEFAULT 0,
                win_rate_pct     REAL NOT NULL DEFAULT 0.0,
                net_r            REAL NOT NULL DEFAULT 0.0,
                profit_factor    REAL NOT NULL DEFAULT 0.0,
                candles_analyzed INTEGER NOT NULL DEFAULT 0,
                top_cause        TEXT NOT NULL DEFAULT '',
                created_at       INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS live_signal_log (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol           TEXT NOT NULL,
                resolution       TEXT NOT NULL,
                strategy         TEXT NOT NULL,
                side             TEXT NOT NULL,
                entry_price      REAL NOT NULL DEFAULT 0.0,
                stop_loss        REAL NOT NULL DEFAULT 0.0,
                take_profit      REAL NOT NULL DEFAULT 0.0,
                confluence_score REAL NOT NULL DEFAULT 0.0,
                status           TEXT NOT NULL DEFAULT 'SENT',
                promoted_to_live INTEGER NOT NULL DEFAULT 0,
                created_at       INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS daily_report_log (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                report_day_ist  TEXT NOT NULL,
                tp_hits         INTEGER NOT NULL DEFAULT 0,
                sl_hits         INTEGER NOT NULL DEFAULT 0,
                net_r           REAL NOT NULL DEFAULT 0.0,
                upgrades_count  INTEGER NOT NULL DEFAULT 0,
                sent_telegram   INTEGER NOT NULL DEFAULT 0,
                trigger_mode    TEXT NOT NULL DEFAULT 'scheduled',
                created_at      INTEGER NOT NULL
            )
        """)
        conn.commit()


def record_backtest_activity_sync(
    *,
    symbol: str,
    resolution: str,
    strategy: str,
    total_trades: int,
    tp_hits: int,
    sl_hits: int,
    win_rate_pct: float,
    net_r: float,
    profit_factor: float = 0.0,
    candles_analyzed: int = 0,
    top_cause: str = "",
    created_at: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Record a completed backtest summary row for the 24h daily report."""
    db_file = _default_db_path(db_path)
    _ensure_report_tables(db_file)
    ts_val = int(created_at if created_at is not None else time.time())
    with sqlite3.connect(db_file) as conn:
        cur = conn.execute(
            """INSERT INTO backtest_activity_log (
                   symbol, resolution, strategy, total_trades, tp_hits, sl_hits,
                   win_rate_pct, net_r, profit_factor, candles_analyzed, top_cause, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                str(symbol).upper(),
                str(resolution),
                str(strategy),
                int(total_trades),
                int(tp_hits),
                int(sl_hits),
                float(win_rate_pct if math.isfinite(float(win_rate_pct)) else 0.0),
                float(net_r if math.isfinite(float(net_r)) else 0.0),
                float(profit_factor if math.isfinite(float(profit_factor)) else 0.0),
                int(candles_analyzed),
                str(top_cause or ""),
                ts_val,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def record_live_signal_event_sync(
    *,
    symbol: str,
    resolution: str,
    strategy: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    confluence_score: float = 0.0,
    status: str = "SENT",
    promoted_to_live: bool = False,
    created_at: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Record a live/shadow signal evaluation event for the 24h daily report."""
    db_file = _default_db_path(db_path)
    _ensure_report_tables(db_file)
    ts_val = int(created_at if created_at is not None else time.time())
    with sqlite3.connect(db_file) as conn:
        cur = conn.execute(
            """INSERT INTO live_signal_log (
                   symbol, resolution, strategy, side, entry_price, stop_loss,
                   take_profit, confluence_score, status, promoted_to_live, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                str(symbol).upper(),
                str(resolution),
                str(strategy),
                str(side).upper(),
                float(entry_price or 0.0),
                float(stop_loss or 0.0),
                float(take_profit or 0.0),
                float(confluence_score if math.isfinite(float(confluence_score)) else 0.0),
                str(status),
                1 if promoted_to_live else 0,
                ts_val,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def _humanize_cause(raw_cause: str, session: str = "", outcome: str = "", r_mult: float = 0.0) -> str:
    code = str(raw_cause or "").strip().upper()
    if code in _SL_CAUSE_LABELS:
        return _SL_CAUSE_LABELS[code]
    sess = str(session or "").strip().upper()
    out_u = str(outcome or "").strip().upper()
    is_win = out_u in ("WIN", "TP", "TP_HIT") or float(r_mult or 0.0) > 0.0
    if is_win:
        if "NY" in sess:
            return "NY Sweep Win"
        if "LONDON" in sess:
            return "London Sweep Win"
        if "ASIA" in sess:
            return "Asian Breakout Win"
        return "Trend Sweep Win"
    if "ASIA" in sess:
        return "Asian Chop SL"
    if "NEWS" in code:
        return "News Spike SL"
    if "TIGHT" in code:
        return "SL Too Tight"
    if "COUNTER" in code:
        return "Counter-Trend SL"
    if code:
        return clean_plain_english(code.title())
    return "Normal SL Pullback"


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (name,),
    ).fetchone()
    return row is not None


def _inspect_data_sync_health(
    *,
    now_ts: int,
    data_dir: Path,
    db_file: Path,
) -> Dict[str, Any]:
    """Scan local Parquet files and recent SQLite ticker snapshots to score data sync health."""
    parquet_files = 0
    fresh_files = 0
    stale_feeds: List[str] = []
    total_candles = 0
    latest_bar_ts = 0

    for sym in TRACKED_SYMBOLS:
        for res in TRACKED_RESOLUTIONS:
            p = data_dir / f"{sym}_{res}.parquet"
            if not p.exists():
                continue
            parquet_files += 1
            try:
                df = pd.read_parquet(p, columns=[])
                rows_cnt = int(len(df))
                total_candles += rows_cnt
                last_ts = int(df.index[-1]) if rows_cnt > 0 else 0
                if last_ts > latest_bar_ts:
                    latest_bar_ts = last_ts
                max_age = 3600 if res == "15m" else (10800 if res == "1h" else 172800)
                if last_ts > 0 and (now_ts - last_ts) <= max_age:
                    fresh_files += 1
                else:
                    stale_feeds.append(f"{sym} {res}")
            except Exception:
                stale_feeds.append(f"{sym} {res}")

    ticker_ticks_24h = 0
    if db_file.exists():
        try:
            with sqlite3.connect(db_file) as conn:
                if _table_exists(conn, "ticker_snapshots"):
                    r = conn.execute(
                        "SELECT COUNT(*) FROM ticker_snapshots WHERE ts >= ?",
                        (now_ts - 86400,),
                    ).fetchone()
                    ticker_ticks_24h = int(r[0]) if r else 0
        except Exception:
            ticker_ticks_24h = 0

    lag_mins = max(0, round((now_ts - latest_bar_ts) / 60)) if latest_bar_ts > 0 else None
    if parquet_files == 0:
        status = "Needs Sync"
        summary = "No local Parquet datasets found yet."
    elif fresh_files == parquet_files:
        status = "Healthy"
        summary = f"{parquet_files}/{parquet_files} feeds fresh ({total_candles:,} candles synced)"
    elif fresh_files >= max(1, parquet_files // 2):
        status = "Healthy (Partial Sync)"
        summary = f"{fresh_files}/{parquet_files} feeds fresh · Stale: {', '.join(stale_feeds[:3])}"
    else:
        status = "Stale Warning"
        summary = f"{fresh_files}/{parquet_files} feeds fresh · Lagging: {', '.join(stale_feeds[:3])}"

    return {
        "status": status,
        "summary": summary,
        "parquet_files": parquet_files,
        "fresh_files": fresh_files,
        "total_candles": total_candles,
        "stale_feeds": stale_feeds[:6],
        "latest_bar_lag_mins": lag_mins,
        "ticker_ticks_24h": ticker_ticks_24h,
    }


def _generate_actionable_tips(
    *,
    win_rate_pct: float,
    total_outcomes: int,
    strategy_rows: List[Dict[str, Any]],
    upgrades_count: int,
    data_health: Dict[str, Any],
) -> List[str]:
    """Generate 1–2 concise, deterministic plain-English improvement tips."""
    tips: List[str] = []
    all_causes = " ".join(str(r.get("root_cause", "")) for r in strategy_rows)

    if "Asian Chop SL" in all_causes:
        tips.append("Filter out low-volume Asian session entries on choppy pairs and focus on 13:30–22:30 IST London/NY overlap.")
    if "SL Too Tight" in all_causes:
        tips.append("Widen SL buffer by +0.15x ATR in AI Strategy Lab to reduce routine wick stop-outs.")
    elif "Counter-Trend SL" in all_causes:
        tips.append("Enable 1H/1D trend alignment filtering so counter-trend setups don't drag Net R.")

    if len(tips) < 2 and total_outcomes >= 4 and win_rate_pct < 45.0:
        tips.append("Raise minimum setup threshold to Confluence >= 75% to filter weak signals.")

    if len(tips) < 2 and str(data_health.get("status", "")).startswith(("Stale", "Needs")):
        tips.append("Run a 90-day Parquet sync from Backtest & Quant Lab so MTF indicators stay fresh.")

    if not tips:
        if upgrades_count > 0:
            tips.append("Review newly promoted AI Strategy Lab upgrades across 15m and 1h before scaling allocation.")
        else:
            tips.append("Run an AI Strategy Lab 5-regime diagnostic to spot SL leaks and promote `v1 -> v2` improvements.")

    return tips[:2]


def collect_24h_report_data(
    *,
    now_ts: Optional[int] = None,
    lookback_hours: int = 24,
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Aggregate all 24-hour trading, backtest, AI Lab, and data health telemetry from SQLite & Parquet."""
    cur_now = int(now_ts if now_ts is not None else time.time())
    cutoff_ts = cur_now - max(1, int(lookback_hours)) * 3600
    db_file = _default_db_path(db_path)
    d_dir = _default_data_dir(data_dir)
    _ensure_report_tables(db_file)

    tp_hits = 0
    sl_hits = 0
    net_r = 0.0
    backtest_runs = 0
    backtest_candles = 0
    live_signals_count = 0
    shadow_signals_count = 0
    triggered_alerts_count = 0

    strat_map: Dict[str, Dict[str, Any]] = {}

    def _bucket(strat_id: str) -> Dict[str, Any]:
        key = str(strat_id or "rp-strategy").strip() or "rp-strategy"
        if key not in strat_map:
            strat_map[key] = {
                "strategy_id": key,
                "strategy_name": humanize_strategy_name(key),
                "tp_hits": 0,
                "sl_hits": 0,
                "net_r": 0.0,
                "win_causes": {},
                "loss_causes": {},
            }
        return strat_map[key]

    seen_dm_keys = set()
    evo_runs_24h = 0
    evo_candles = 0
    tested_strategies: set[str] = set()
    upgrades_list: List[Dict[str, Any]] = []

    with sqlite3.connect(db_file) as conn:
        conn.row_factory = sqlite3.Row

        # 1. Backtest activity log (last 24h)
        if _table_exists(conn, "backtest_activity_log"):
            bt_rows = conn.execute(
                "SELECT * FROM backtest_activity_log WHERE created_at >= ? ORDER BY created_at DESC",
                (cutoff_ts,),
            ).fetchall()
            for r in bt_rows:
                backtest_runs += 1
                bt_tp = int(r["tp_hits"] or 0)
                bt_sl = int(r["sl_hits"] or 0)
                bt_r = float(r["net_r"] or 0.0)
                tp_hits += bt_tp
                sl_hits += bt_sl
                net_r += bt_r
                backtest_candles += int(r["candles_analyzed"] or 0)
                sid = str(r["strategy"])
                tested_strategies.add(sid)
                b = _bucket(sid)
                b["tp_hits"] += bt_tp
                b["sl_hits"] += bt_sl
                b["net_r"] += bt_r
                cause = str(r["top_cause"] or "").strip()
                if cause:
                    if bt_tp >= bt_sl:
                        b["win_causes"][cause] = b["win_causes"].get(cause, 0) + max(1, bt_tp)
                    else:
                        b["loss_causes"][cause] = b["loss_causes"].get(cause, 0) + max(1, bt_sl)

        # 2. Decision memory (last 24h live/non-duplicate outcomes)
        if _table_exists(conn, "decision_memory"):
            dm_rows = conn.execute(
                "SELECT * FROM decision_memory WHERE ts >= ? ORDER BY ts DESC",
                (cutoff_ts,),
            ).fetchall()
            for r in dm_rows:
                src = str(r["source"] or "").lower()
                # Avoid double-counting if backtest_activity_log already counted recent backtest runs
                if src == "backtest" and backtest_runs > 0:
                    continue
                sid = str(r["strategy"])
                key_t = (str(r["symbol"]).upper(), sid, int(r["ts"]))
                seen_dm_keys.add(key_t)
                out_u = str(r["outcome"] or "").upper()
                rm = float(r["r_multiple"] or 0.0)
                is_win = out_u == "WIN" or rm > 0.0
                b = _bucket(sid)
                if is_win:
                    tp_hits += 1
                    b["tp_hits"] += 1
                    c_lbl = _humanize_cause("", session=str(r["session"] or ""), outcome="WIN", r_mult=rm)
                    b["win_causes"][c_lbl] = b["win_causes"].get(c_lbl, 0) + 1
                else:
                    sl_hits += 1
                    b["sl_hits"] += 1
                    c_lbl = _humanize_cause(
                        str(r["lesson_text"] or ""),
                        session=str(r["session"] or ""),
                        outcome="LOSS",
                        r_mult=rm,
                    )
                    b["loss_causes"][c_lbl] = b["loss_causes"].get(c_lbl, 0) + 1
                net_r += rm
                b["net_r"] += rm

        # 3. Trade journal (last 24h)
        if _table_exists(conn, "trade_journal"):
            tj_rows = conn.execute(
                "SELECT * FROM trade_journal WHERE closed_at >= ? ORDER BY closed_at DESC",
                (cutoff_ts,),
            ).fetchall()
            for r in tj_rows:
                sid = str(r["strategy"])
                key_t = (str(r["symbol"]).upper(), sid, int(r["closed_at"]))
                if key_t in seen_dm_keys:
                    continue
                rm = float(r["realized_r"] or 0.0)
                er = str(r["exit_reason"] or "").upper()
                is_win = ("TP" in er) or rm > 0.0
                b = _bucket(sid)
                if is_win:
                    tp_hits += 1
                    b["tp_hits"] += 1
                    c_lbl = _humanize_cause("", session=str(r["session"] or ""), outcome="WIN", r_mult=rm)
                    b["win_causes"][c_lbl] = b["win_causes"].get(c_lbl, 0) + 1
                else:
                    sl_hits += 1
                    b["sl_hits"] += 1
                    c_lbl = _humanize_cause(er, session=str(r["session"] or ""), outcome="LOSS", r_mult=rm)
                    b["loss_causes"][c_lbl] = b["loss_causes"].get(c_lbl, 0) + 1
                net_r += rm
                b["net_r"] += rm

        # 4. Live signal & shadow signal counts + chart alerts triggered
        if _table_exists(conn, "live_signal_log"):
            r_live = conn.execute(
                "SELECT COUNT(*) FROM live_signal_log WHERE created_at >= ?",
                (cutoff_ts,),
            ).fetchone()
            live_signals_count = int(r_live[0]) if r_live else 0

        if _table_exists(conn, "shadow_research_log"):
            r_shad = conn.execute(
                "SELECT COUNT(*) FROM shadow_research_log WHERE created_at >= ?",
                (cutoff_ts,),
            ).fetchone()
            shadow_signals_count = int(r_shad[0]) if r_shad else 0

        if _table_exists(conn, "chart_alerts"):
            r_al = conn.execute(
                "SELECT COUNT(*) FROM chart_alerts WHERE triggered=1 AND COALESCE(triggered_at, 0) >= ?",
                (cutoff_ts,),
            ).fetchone()
            triggered_alerts_count = int(r_al[0]) if r_al else 0

        # 5. AI Strategy Lab Evolution runs & upgrades
        if _table_exists(conn, "strategy_evolution_runs"):
            evo_rows = conn.execute(
                "SELECT * FROM strategy_evolution_runs WHERE created_at >= ? ORDER BY created_at DESC",
                (cutoff_ts,),
            ).fetchall()
            for r in evo_rows:
                evo_runs_24h += 1
                sid = str(r["strategy_id"])
                tested_strategies.add(sid)
                iters = max(1, int(r["iterations"] or 1))
                evo_candles += iters * 500
                cause = _humanize_cause(str(r["dominant_sl_cause"] or ""), outcome="LOSS")
                b = _bucket(sid)
                if cause:
                    b["loss_causes"][cause] = b["loss_causes"].get(cause, 0) + 1

        if _table_exists(conn, "ai_agent_upgrades"):
            up_rows = conn.execute(
                "SELECT * FROM ai_agent_upgrades WHERE created_at >= ? ORDER BY created_at DESC",
                (cutoff_ts,),
            ).fetchall()
            for r in up_rows:
                sid = str(r["strategy_id"])
                tested_strategies.add(sid)
                db_ver = max(1, int(r["version"] or 1))
                from_v = db_ver
                to_v = db_ver + 1
                try:
                    oos_b = json.loads(r["oos_before_json"] or "{}")
                    oos_a = json.loads(r["oos_after_json"] or "{}")
                except Exception:
                    oos_b, oos_a = {}, {}
                upgrades_list.append({
                    "strategy_id": sid,
                    "strategy_name": humanize_strategy_name(sid),
                    "symbol": str(r["symbol"] or "ALL").upper(),
                    "from_version": f"v{from_v}",
                    "to_version": f"v{to_v}",
                    "transition": f"v{from_v} -> v{to_v}",
                    "pf_before": round(float(oos_b.get("pf") or 0.0), 2),
                    "pf_after": round(float(oos_a.get("pf") or 0.0), 2),
                    "created_at": int(r["created_at"]),
                })

        if _table_exists(conn, "overnight_tournaments"):
            t_rows = conn.execute(
                "SELECT COUNT(*) FROM overnight_tournaments WHERE created_at >= ?",
                (cutoff_ts,),
            ).fetchall()
            if t_rows and int(t_rows[0][0] or 0) > 0:
                evo_runs_24h += int(t_rows[0][0])

    # Build strategy-by-strategy summary list
    strategy_breakdown: List[Dict[str, Any]] = []
    for sid, b in strat_map.items():
        tot = b["tp_hits"] + b["sl_hits"]
        wr = (b["tp_hits"] / tot * 100.0) if tot > 0 else 0.0
        cause_parts: List[str] = []
        if b["win_causes"]:
            top_w = max(b["win_causes"].items(), key=lambda x: x[1])[0]
            cause_parts.append(top_w)
        if b["loss_causes"]:
            top_l = max(b["loss_causes"].items(), key=lambda x: x[1])[0]
            cause_parts.append(top_l)
        root_cause = " · ".join(cause_parts) if cause_parts else "No SL Leaks Detected"
        strategy_breakdown.append({
            "strategy_id": sid,
            "strategy_name": b["strategy_name"],
            "tp_hits": b["tp_hits"],
            "sl_hits": b["sl_hits"],
            "win_rate_pct": round(wr, 1),
            "net_r": round(b["net_r"], 2),
            "root_cause": root_cause,
        })
    strategy_breakdown.sort(key=lambda x: (x["tp_hits"] + x["sl_hits"], x["net_r"]), reverse=True)

    total_outcomes = tp_hits + sl_hits
    overall_wr = round((tp_hits / total_outcomes) * 100.0, 1) if total_outcomes > 0 else 0.0
    net_r_clean = round(net_r if math.isfinite(net_r) else 0.0, 2)

    data_health = _inspect_data_sync_health(now_ts=cur_now, data_dir=d_dir, db_file=db_file)
    total_candles_lab = backtest_candles + evo_candles
    if total_candles_lab == 0 and data_health["total_candles"] > 0 and (tested_strategies or evo_runs_24h > 0):
        total_candles_lab = int(data_health["total_candles"])

    tips = _generate_actionable_tips(
        win_rate_pct=overall_wr,
        total_outcomes=total_outcomes,
        strategy_rows=strategy_breakdown,
        upgrades_count=len(upgrades_list),
        data_health=data_health,
    )

    ist_now = datetime.fromtimestamp(cur_now, tz=IST_TZ)
    return {
        "generated_at": cur_now,
        "generated_at_ist": ist_now.strftime("%d %b %Y, %H:%M IST"),
        "report_day_ist": ist_now.strftime("%Y-%m-%d"),
        "lookback_hours": int(lookback_hours),
        "overall": {
            "tp_hits": int(tp_hits),
            "sl_hits": int(sl_hits),
            "total_outcomes": int(total_outcomes),
            "win_rate_pct": float(overall_wr),
            "net_r": float(net_r_clean),
            "backtest_runs": int(backtest_runs),
            "live_signals_count": int(live_signals_count),
            "shadow_signals_count": int(shadow_signals_count),
            "triggered_alerts_count": int(triggered_alerts_count),
        },
        "strategies": strategy_breakdown,
        "ai_lab": {
            "strategies_tested_count": len(tested_strategies),
            "strategies_tested": sorted(humanize_strategy_name(s) for s in tested_strategies),
            "runs_count": int(evo_runs_24h),
            "candles_analyzed": int(total_candles_lab),
            "upgrades_count": len(upgrades_list),
            "upgrades": upgrades_list,
        },
        "data_health": data_health,
        "tips": tips,
    }


def format_daily_report_html(report: Dict[str, Any]) -> str:
    """Render the 24-hour aggregated summary as a clean Telegram HTML message."""
    ov = report.get("overall") or {}
    strats: List[Dict[str, Any]] = report.get("strategies") or []
    ai = report.get("ai_lab") or {}
    dh = report.get("data_health") or {}
    tips: List[str] = report.get("tips") or []

    tp = int(ov.get("tp_hits", 0))
    sl = int(ov.get("sl_hits", 0))
    wr = float(ov.get("win_rate_pct", 0.0))
    net_r = float(ov.get("net_r", 0.0))
    r_sign = "+" if net_r >= 0 else ""

    lines: List[str] = [
        f"📊 <b>Quant Hydra · 24h Daily Report</b>",
        f"🕒 <i>{escape_html(report.get('generated_at_ist', ''))}</i>",
        "",
        "1️⃣ <b>Overall Performance (24h)</b>",
        f"• TP Hits ✅: <b>{tp}</b> · SL Hits ❌: <b>{sl}</b>",
        f"• Win Rate: <b>{wr:.1f}%</b> · Net R: <b>{r_sign}{net_r:.2f}R</b>",
        (
            f"• Signals Tracked: <b>{int(ov.get('live_signals_count', 0))}</b> live · "
            f"<b>{int(ov.get('shadow_signals_count', 0))}</b> shadow · "
            f"<b>{int(ov.get('backtest_runs', 0))}</b> backtests · "
            f"<b>{int(ov.get('triggered_alerts_count', 0))}</b> alerts"
        ),
        "",
        "2️⃣ <b>Strategy Breakdown</b>",
    ]

    if strats:
        for s in strats[:6]:
            s_net = float(s.get("net_r", 0.0))
            s_sign = "+" if s_net >= 0 else ""
            lines.append(
                f"• <b>{escape_html(s.get('strategy_name', ''))}</b>: "
                f"{int(s.get('tp_hits', 0))} TP ✅ / {int(s.get('sl_hits', 0))} SL ❌ "
                f"({s_sign}{s_net:.2f}R) — <i>{escape_html(s.get('root_cause', ''))}</i>"
            )
    else:
        lines.append("• Quiet 24h window — no closed trade outcomes logged yet.")

    lines.extend([
        "",
        "3️⃣ <b>AI Strategy Lab Activity</b>",
        (
            f"• Strategies Tested: <b>{int(ai.get('strategies_tested_count', 0))}</b> "
            f"({int(ai.get('runs_count', 0))} diagnostic/evo runs)"
        ),
        f"• Candles Analyzed: <b>{int(ai.get('candles_analyzed', 0)):,}</b> bars",
    ])
    upgrades = ai.get("upgrades") or []
    if upgrades:
        up_strs = [
            f"{escape_html(u.get('strategy_name', ''))} ({escape_html(u.get('symbol', 'ALL'))} "
            f"{escape_html(u.get('transition', 'v1 -> v2'))}, PF {u.get('pf_before', 0):.2f} → {u.get('pf_after', 0):.2f})"
            for u in upgrades[:4]
        ]
        lines.append(f"• Upgrades Applied ✅: {', '.join(up_strs)}")
    else:
        lines.append("• Upgrades Applied: None in last 24h")

    lines.extend([
        "",
        "4️⃣ <b>Data Sync Health &amp; Next-Day Tips</b>",
        f"• 📡 Feed Status: <b>{escape_html(dh.get('status', 'Healthy'))}</b> — {escape_html(dh.get('summary', ''))}",
    ])
    for tip in tips[:2]:
        lines.append(f"• 💡 <i>{escape_html(tip)}</i>")

    return "\n".join(lines)


def _record_report_delivery(
    report: Dict[str, Any],
    *,
    sent: bool,
    trigger_mode: str = "manual",
    db_path: Optional[Path] = None,
) -> None:
    db_file = _default_db_path(db_path)
    _ensure_report_tables(db_file)
    ov = report.get("overall") or {}
    ai = report.get("ai_lab") or {}
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            """INSERT INTO daily_report_log (
                   report_day_ist, tp_hits, sl_hits, net_r, upgrades_count,
                   sent_telegram, trigger_mode, created_at
               ) VALUES (?,?,?,?,?,?,?,?)""",
            (
                str(report.get("report_day_ist") or ""),
                int(ov.get("tp_hits", 0)),
                int(ov.get("sl_hits", 0)),
                float(ov.get("net_r", 0.0)),
                int(ai.get("upgrades_count", 0)),
                1 if sent else 0,
                str(trigger_mode),
                int(time.time()),
            ),
        )
        conn.commit()


def has_sent_scheduled_report_today(
    day_key_ist: str,
    *,
    db_path: Optional[Path] = None,
) -> bool:
    """Return True if an automatic 08:00 IST report already ran for `day_key_ist`."""
    db_file = _default_db_path(db_path)
    _ensure_report_tables(db_file)
    with sqlite3.connect(db_file) as conn:
        row = conn.execute(
            """SELECT id FROM daily_report_log
               WHERE report_day_ist=? AND trigger_mode='scheduled' LIMIT 1""",
            (str(day_key_ist),),
        ).fetchone()
    return row is not None


async def generate_and_send_daily_report(
    *,
    notifier: Optional[TelegramNotifier] = None,
    trigger_mode: str = "manual",
    now_ts: Optional[int] = None,
    lookback_hours: int = 24,
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build 24h metrics, format HTML emoji summary, send via TelegramNotifier, and persist log."""
    report = await asyncio.to_thread(
        collect_24h_report_data,
        now_ts=now_ts,
        lookback_hours=lookback_hours,
        db_path=db_path,
        data_dir=data_dir,
    )
    html_text = format_daily_report_html(report)
    bot = notifier or TelegramNotifier()
    tg_res = await bot.send_daily_report(html_text)
    await asyncio.to_thread(
        _record_report_delivery,
        report,
        sent=bool(tg_res.get("sent")),
        trigger_mode=trigger_mode,
        db_path=db_path,
    )
    return {
        "report": report,
        "html": html_text,
        "telegram": tg_res,
    }


def seconds_until_next_8am_ist(now_utc: Optional[datetime] = None) -> float:
    """Compute seconds remaining until next 08:00:00 AM IST (UTC+05:30)."""
    ref = (now_utc or datetime.now(timezone.utc)).astimezone(IST_TZ)
    target = ref.replace(hour=8, minute=0, second=0, microsecond=0)
    if target <= ref:
        target = target + timedelta(days=1)
    return max(1.0, (target - ref).total_seconds())


async def daily_report_scheduler_loop(
    notifier_factory: Any,
    *,
    db_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
) -> None:
    """Background loop waking daily at 08:00 AM IST to dispatch the 24h Telegram report."""
    while True:
        try:
            wait_s = seconds_until_next_8am_ist()
            logger.info("Daily 08:00 IST Telegram report scheduled in %.0fs.", wait_s)
            await asyncio.sleep(wait_s)
            ist_day = datetime.now(IST_TZ).strftime("%Y-%m-%d")
            if not has_sent_scheduled_report_today(ist_day, db_path=db_path):
                notifier = notifier_factory() if callable(notifier_factory) else TelegramNotifier()
                await generate_and_send_daily_report(
                    notifier=notifier,
                    trigger_mode="scheduled",
                    db_path=db_path,
                    data_dir=data_dir,
                )
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Daily 08:00 IST report scheduler iteration failed: %s", exc)
            await asyncio.sleep(60.0)
