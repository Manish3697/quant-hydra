"""
Quant Hydra — backend/tradeguard.py
===================================
EdgeFlo Discipline Suite:
  1. `TradeGuardEngine`: SQLite-persisted execution guardrails:
       - `max_daily_loss_r = 2.0`
       - `max_trades_per_day = 4`
       - `loss_streak_cooldown = 30m` after `2` consecutive SL hits
       - `news_lockout = ±15m` around Forex Factory Red Folder events
       - `require_htf_alignment = True`
       - 4-item Pre-Session Checklist gate before unlocking execution
  2. Auto-Journal (`trade_journal`): logs every settled trade (`strategy, session,
     rr_planned, realized_r, net_pnl, mfe_r, mae_r, rule_compliant, emotion_tag, notes`)
  3. Live `EdgeScore` (`40%` Rule Compliance + `35%` Expectancy + `25%` Drawdown Control)
  4. `generate_session_review`: outputs strictly:
       - `1 Winning Pattern`
       - `1 Costly Mistake`
       - `1 Rule for Next Session`
"""

from __future__ import annotations

import math
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from backend.news_calendar import get_red_folder_calendar
from core.config import cfg

_IST_TZ = timezone(timedelta(hours=5, minutes=30))

DEFAULT_TRADEGUARD_RULES: Dict[str, Any] = {
    "max_daily_loss_r": 2.0,
    "max_trades_per_day": 4,
    "loss_streak_limit": 2,
    "loss_streak_cooldown_mins": 30,
    "news_lockout_mins": 15,
    "require_htf_alignment": True,
    "require_pre_session_checklist": True,
    "guard_reset_at": 0,
}

CHECKLIST_FIELDS: tuple[str, ...] = (
    "htf_bias_confirmed",
    "strategy_locked",
    "max_daily_risk_set",
    "red_news_checked",
)


def _ist_day_key(ts: Optional[int] = None) -> tuple[str, int]:
    now_s = int(ts if ts is not None else time.time())
    dt = datetime.fromtimestamp(now_s, tz=_IST_TZ)
    day_start = datetime(dt.year, dt.month, dt.day, tzinfo=_IST_TZ)
    return dt.strftime("%Y-%m-%d"), int(day_start.timestamp())


class TradeGuardEngine:
    """SQLite-backed pre-trade discipline guardrails, checklist, journal, and EdgeScore."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else Path(cfg["data"]["sqlite_db"])
        self._init_tables()

    def _init_tables(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tradeguard_rules (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    max_daily_loss_r REAL NOT NULL DEFAULT 2.0,
                    max_trades_per_day INTEGER NOT NULL DEFAULT 4,
                    loss_streak_limit INTEGER NOT NULL DEFAULT 2,
                    loss_streak_cooldown_mins INTEGER NOT NULL DEFAULT 30,
                    news_lockout_mins INTEGER NOT NULL DEFAULT 15,
                    require_htf_alignment INTEGER NOT NULL DEFAULT 1,
                    require_pre_session_checklist INTEGER NOT NULL DEFAULT 1,
                    guard_reset_at INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS pre_session_checklists (
                    day_key TEXT PRIMARY KEY,
                    htf_bias_confirmed INTEGER NOT NULL DEFAULT 0,
                    strategy_locked INTEGER NOT NULL DEFAULT 0,
                    max_daily_risk_set INTEGER NOT NULL DEFAULT 0,
                    red_news_checked INTEGER NOT NULL DEFAULT 0,
                    locked_strategy TEXT DEFAULT 'rp-strategy',
                    htf_bias_note TEXT DEFAULT '',
                    updated_at INTEGER NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS trade_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    paper_trade_id INTEGER,
                    symbol TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    side TEXT NOT NULL,
                    session TEXT NOT NULL DEFAULT 'OFF_PEAK',
                    entry_price REAL NOT NULL,
                    exit_price REAL,
                    rr_planned REAL NOT NULL DEFAULT 2.0,
                    realized_r REAL NOT NULL DEFAULT 0.0,
                    net_pnl REAL NOT NULL DEFAULT 0.0,
                    mfe_r REAL NOT NULL DEFAULT 0.0,
                    mae_r REAL NOT NULL DEFAULT 0.0,
                    rule_compliant INTEGER NOT NULL DEFAULT 1,
                    emotion_tag TEXT NOT NULL DEFAULT 'Disciplined',
                    notes TEXT NOT NULL DEFAULT '',
                    exit_reason TEXT NOT NULL DEFAULT '',
                    opened_at INTEGER NOT NULL,
                    closed_at INTEGER NOT NULL
                )
            """)
            conn.execute(
                """INSERT OR IGNORE INTO tradeguard_rules
                   (id, max_daily_loss_r, max_trades_per_day, loss_streak_limit,
                    loss_streak_cooldown_mins, news_lockout_mins, require_htf_alignment,
                    require_pre_session_checklist, guard_reset_at, updated_at)
                   VALUES (1, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                (
                    DEFAULT_TRADEGUARD_RULES["max_daily_loss_r"],
                    DEFAULT_TRADEGUARD_RULES["max_trades_per_day"],
                    DEFAULT_TRADEGUARD_RULES["loss_streak_limit"],
                    DEFAULT_TRADEGUARD_RULES["loss_streak_cooldown_mins"],
                    DEFAULT_TRADEGUARD_RULES["news_lockout_mins"],
                    1,
                    1,
                    int(time.time()),
                ),
            )
            conn.commit()

    def get_rules(self) -> Dict[str, Any]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM tradeguard_rules WHERE id=1").fetchone()
        if row is None:
            return dict(DEFAULT_TRADEGUARD_RULES)
        return {
            "max_daily_loss_r": float(row["max_daily_loss_r"]),
            "max_trades_per_day": int(row["max_trades_per_day"]),
            "loss_streak_limit": int(row["loss_streak_limit"]),
            "loss_streak_cooldown_mins": int(row["loss_streak_cooldown_mins"]),
            "news_lockout_mins": int(row["news_lockout_mins"]),
            "require_htf_alignment": bool(row["require_htf_alignment"]),
            "require_pre_session_checklist": bool(row["require_pre_session_checklist"]),
            "guard_reset_at": int(row["guard_reset_at"]),
            "updated_at": int(row["updated_at"]),
        }

    def update_rules(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        curr = self.get_rules()
        merged = {
            "max_daily_loss_r": max(0.5, float(updates.get("max_daily_loss_r", curr["max_daily_loss_r"]))),
            "max_trades_per_day": max(1, int(updates.get("max_trades_per_day", curr["max_trades_per_day"]))),
            "loss_streak_limit": max(1, int(updates.get("loss_streak_limit", curr["loss_streak_limit"]))),
            "loss_streak_cooldown_mins": max(0, int(updates.get("loss_streak_cooldown_mins", curr["loss_streak_cooldown_mins"]))),
            "news_lockout_mins": max(0, int(updates.get("news_lockout_mins", curr["news_lockout_mins"]))),
            "require_htf_alignment": bool(updates.get("require_htf_alignment", curr["require_htf_alignment"])),
            "require_pre_session_checklist": bool(updates.get("require_pre_session_checklist", curr["require_pre_session_checklist"])),
            "guard_reset_at": int(updates.get("guard_reset_at", curr["guard_reset_at"])),
        }
        now_ts = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """UPDATE tradeguard_rules
                   SET max_daily_loss_r=?, max_trades_per_day=?, loss_streak_limit=?,
                       loss_streak_cooldown_mins=?, news_lockout_mins=?,
                       require_htf_alignment=?, require_pre_session_checklist=?,
                       guard_reset_at=?, updated_at=?
                   WHERE id=1""",
                (
                    merged["max_daily_loss_r"],
                    merged["max_trades_per_day"],
                    merged["loss_streak_limit"],
                    merged["loss_streak_cooldown_mins"],
                    merged["news_lockout_mins"],
                    1 if merged["require_htf_alignment"] else 0,
                    1 if merged["require_pre_session_checklist"] else 0,
                    merged["guard_reset_at"],
                    now_ts,
                ),
            )
            conn.commit()
        return self.get_rules()

    def mark_session_reset(self, now_ts: Optional[int] = None) -> None:
        self.update_rules({"guard_reset_at": int(now_ts if now_ts is not None else time.time())})

    def get_checklist(self, day_key: Optional[str] = None) -> Dict[str, Any]:
        dk = day_key or _ist_day_key()[0]
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM pre_session_checklists WHERE day_key=?", (dk,)).fetchone()
        if row is None:
            return {
                "day_key": dk,
                "htf_bias_confirmed": False,
                "strategy_locked": False,
                "max_daily_risk_set": False,
                "red_news_checked": False,
                "locked_strategy": "rp-strategy",
                "htf_bias_note": "",
                "completed": False,
                "updated_at": 0,
            }
        rec = {
            "day_key": str(row["day_key"]),
            "htf_bias_confirmed": bool(row["htf_bias_confirmed"]),
            "strategy_locked": bool(row["strategy_locked"]),
            "max_daily_risk_set": bool(row["max_daily_risk_set"]),
            "red_news_checked": bool(row["red_news_checked"]),
            "locked_strategy": str(row["locked_strategy"] or "rp-strategy"),
            "htf_bias_note": str(row["htf_bias_note"] or ""),
            "updated_at": int(row["updated_at"]),
        }
        rec["completed"] = all(rec[f] for f in CHECKLIST_FIELDS)
        return rec

    def save_checklist(self, data: Dict[str, Any], day_key: Optional[str] = None) -> Dict[str, Any]:
        dk = day_key or _ist_day_key()[0]
        curr = self.get_checklist(dk)
        now_ts = int(time.time())
        vals = {f: bool(data.get(f, curr[f])) for f in CHECKLIST_FIELDS}
        locked_strat = str(data.get("locked_strategy", curr["locked_strategy"]) or "rp-strategy")
        note = str(data.get("htf_bias_note", curr["htf_bias_note"]) or "")
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO pre_session_checklists
                   (day_key, htf_bias_confirmed, strategy_locked, max_daily_risk_set,
                    red_news_checked, locked_strategy, htf_bias_note, updated_at)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(day_key) DO UPDATE SET
                     htf_bias_confirmed=excluded.htf_bias_confirmed,
                     strategy_locked=excluded.strategy_locked,
                     max_daily_risk_set=excluded.max_daily_risk_set,
                     red_news_checked=excluded.red_news_checked,
                     locked_strategy=excluded.locked_strategy,
                     htf_bias_note=excluded.htf_bias_note,
                     updated_at=excluded.updated_at""",
                (
                    dk,
                    1 if vals["htf_bias_confirmed"] else 0,
                    1 if vals["strategy_locked"] else 0,
                    1 if vals["max_daily_risk_set"] else 0,
                    1 if vals["red_news_checked"] else 0,
                    locked_strat,
                    note,
                    now_ts,
                ),
            )
            conn.commit()
        return self.get_checklist(dk)

    def log_trade_journal(
        self,
        *,
        paper_trade_id: Optional[int] = None,
        symbol: str,
        strategy: str,
        side: str,
        session: str = "OFF_PEAK",
        entry_price: float,
        exit_price: Optional[float],
        rr_planned: float = 2.0,
        realized_r: float = 0.0,
        net_pnl: float = 0.0,
        mfe_r: float = 0.0,
        mae_r: float = 0.0,
        rule_compliant: bool = True,
        emotion_tag: str = "Disciplined",
        notes: str = "",
        exit_reason: str = "",
        opened_at: Optional[int] = None,
        closed_at: Optional[int] = None,
    ) -> int:
        now_ts = int(time.time())
        op_ts = int(opened_at if opened_at is not None else now_ts)
        cl_ts = int(closed_at if closed_at is not None else now_ts)
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """INSERT INTO trade_journal
                   (paper_trade_id, symbol, strategy, side, session, entry_price, exit_price,
                    rr_planned, realized_r, net_pnl, mfe_r, mae_r, rule_compliant,
                    emotion_tag, notes, exit_reason, opened_at, closed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    paper_trade_id,
                    str(symbol).upper(),
                    str(strategy),
                    str(side).upper(),
                    str(session or "OFF_PEAK"),
                    round(float(entry_price), 4),
                    round(float(exit_price), 4) if exit_price is not None else None,
                    round(float(rr_planned), 2),
                    round(float(realized_r), 3),
                    round(float(net_pnl), 4),
                    round(float(mfe_r), 3),
                    round(float(mae_r), 3),
                    1 if rule_compliant else 0,
                    str(emotion_tag or "Disciplined"),
                    str(notes or ""),
                    str(exit_reason or ""),
                    op_ts,
                    cl_ts,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def update_journal_entry(
        self,
        entry_id: int,
        *,
        emotion_tag: Optional[str] = None,
        notes: Optional[str] = None,
        rule_compliant: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        updates = []
        params: List[Any] = []
        if emotion_tag is not None:
            updates.append("emotion_tag=?")
            params.append(str(emotion_tag))
        if notes is not None:
            updates.append("notes=?")
            params.append(str(notes))
        if rule_compliant is not None:
            updates.append("rule_compliant=?")
            params.append(1 if rule_compliant else 0)
        if not updates:
            return None
        params.append(int(entry_id))
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute(f"UPDATE trade_journal SET {', '.join(updates)} WHERE id=?", params)
            conn.commit()
            row = conn.execute("SELECT * FROM trade_journal WHERE id=?", (int(entry_id),)).fetchone()
        return self._decode_journal_row(row) if row is not None else None

    @staticmethod
    def _decode_journal_row(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": int(row["id"]),
            "paper_trade_id": row["paper_trade_id"],
            "symbol": str(row["symbol"]),
            "strategy": str(row["strategy"]),
            "side": str(row["side"]),
            "session": str(row["session"]),
            "entry_price": float(row["entry_price"]),
            "exit_price": float(row["exit_price"]) if row["exit_price"] is not None else None,
            "rr_planned": float(row["rr_planned"]),
            "realized_r": float(row["realized_r"]),
            "net_pnl": float(row["net_pnl"]),
            "mfe_r": float(row["mfe_r"]),
            "mae_r": float(row["mae_r"]),
            "rule_compliant": bool(row["rule_compliant"]),
            "emotion_tag": str(row["emotion_tag"]),
            "notes": str(row["notes"]),
            "exit_reason": str(row["exit_reason"]),
            "opened_at": int(row["opened_at"]),
            "closed_at": int(row["closed_at"]),
        }

    def list_journal(self, limit: int = 100, since_ts: Optional[int] = None) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            if since_ts is not None:
                rows = conn.execute(
                    "SELECT * FROM trade_journal WHERE closed_at >= ? ORDER BY closed_at DESC, id DESC LIMIT ?",
                    (int(since_ts), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM trade_journal ORDER BY closed_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [self._decode_journal_row(r) for r in rows]

    def evaluate_guardrails(
        self,
        *,
        symbol: str = "ETHUSD",
        side: Optional[str] = None,
        htf_bias: Optional[str] = None,
        news_payload: Optional[Dict[str, Any]] = None,
        now_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Evaluate all SQLite-backed TradeGuard discipline limits + Pre-Session Checklist."""
        rules = self.get_rules()
        now_s = int(now_ts if now_ts is not None else time.time())
        dk, day_start = _ist_day_key(now_s)
        checklist = self.get_checklist(dk)
        session_since = max(day_start, int(rules.get("guard_reset_at", 0)))

        # Inspect today's journal trades since last reset / IST midnight
        today_entries = self.list_journal(limit=200, since_ts=session_since)
        # Also include open paper trades placed since session_since if paper_trades table exists
        open_today = 0
        try:
            with sqlite3.connect(self.db_path) as conn:
                r_cnt = conn.execute(
                    "SELECT COUNT(*) FROM paper_trades WHERE status='OPEN' AND opened_at >= ?",
                    (session_since,),
                ).fetchone()
                open_today = int(r_cnt[0]) if r_cnt else 0
        except sqlite3.OperationalError:
            open_today = 0

        trades_today = len(today_entries) + open_today
        daily_pnl_r = round(sum(float(e["realized_r"]) for e in today_entries), 3)

        consec_sl = 0
        last_sl_ts = 0
        for e in today_entries:
            is_sl = ("SL" in str(e["exit_reason"]).upper()) or (str(e["exit_reason"]).upper() == "LIQUIDATED") or float(e["realized_r"]) < -0.05
            if is_sl:
                consec_sl += 1
                if last_sl_ts == 0:
                    last_sl_ts = int(e["closed_at"])
            else:
                break

        reasons: List[str] = []

        # 1. Pre-Session Checklist Gate
        if rules["require_pre_session_checklist"] and not checklist["completed"]:
            missing = [f for f in CHECKLIST_FIELDS if not checklist[f]]
            reasons.append(f"PRE_SESSION_CHECKLIST: Complete all 4 checklist items ({len(missing)} remaining)")

        # 2. Daily Max Loss in R (2.0R default)
        if daily_pnl_r <= -abs(float(rules["max_daily_loss_r"])):
            reasons.append(
                f"DAILY_LOSS_LIMIT: {daily_pnl_r:+.2f}R breached -{abs(float(rules['max_daily_loss_r'])):.2f}R cap"
            )

        # 3. Max Trades Per Day (4 default)
        if trades_today >= int(rules["max_trades_per_day"]):
            reasons.append(
                f"MAX_TRADES_DAY: {trades_today}/{int(rules['max_trades_per_day'])} trades executed today"
            )

        # 4. Loss Streak Cooldown (30m after 2 SLs)
        cooldown_secs = int(rules["loss_streak_cooldown_mins"]) * 60
        cooldown_remaining_sec = 0
        if consec_sl >= int(rules["loss_streak_limit"]) and cooldown_secs > 0 and last_sl_ts > 0:
            elapsed = max(0, now_s - last_sl_ts)
            if elapsed < cooldown_secs:
                cooldown_remaining_sec = cooldown_secs - elapsed
                mins_rem = max(1, int(math.ceil(cooldown_remaining_sec / 60.0)))
                reasons.append(
                    f"LOSS_STREAK_COOLDOWN: {consec_sl} consecutive SLs — locked for {mins_rem}m"
                )

        # 5. Red Folder News Lockout (±15m)
        news_lock_mins = int(rules["news_lockout_mins"])
        news_locked = False
        active_news_title = None
        if news_lock_mins > 0:
            try:
                news_p = news_payload if news_payload is not None else get_red_folder_calendar(currencies=("USD",), now_ts=now_s)
                if bool(news_p.get("is_danger_window")):
                    ev = news_p.get("active_danger_event") or {}
                    news_locked = True
                    active_news_title = f"{ev.get('currency', 'USD')} {ev.get('title', 'High-Impact News')}".strip()
                    reasons.append(f"NEWS_LOCKOUT: ±{news_lock_mins}m Red Folder ({active_news_title})")
                else:
                    for ev in (news_p.get("week_events") or []):
                        m_diff = abs(float(ev.get("minutes_until", 9999)))
                        if m_diff <= float(news_lock_mins):
                            news_locked = True
                            active_news_title = f"{ev.get('currency', 'USD')} {ev.get('title', 'High-Impact News')}"
                            reasons.append(f"NEWS_LOCKOUT: ±{news_lock_mins}m Red Folder ({active_news_title})")
                            break
            except Exception:
                pass

        # 6. HTF Trend Alignment check when order side is provided
        htf_blocked = False
        bias_u = str(htf_bias or "").upper()
        if rules["require_htf_alignment"] and side and bias_u:
            s_u = str(side).upper()
            if (s_u == "LONG" and bias_u == "BEARISH") or (s_u == "SHORT" and bias_u == "BULLISH"):
                htf_blocked = True
                reasons.append(f"HTF_MISALIGNED: {s_u} conflicts with 1H/4H trend bias ({bias_u})")

        allowed = len(reasons) == 0
        return {
            "allowed": allowed,
            "can_place_orders": allowed,
            "symbol": str(symbol).upper(),
            "active_lock_reasons": reasons,
            "primary_reason": reasons[0] if reasons else None,
            "rules": rules,
            "checklist": checklist,
            "stats_today": {
                "day_key": dk,
                "trades_today": trades_today,
                "max_trades_per_day": int(rules["max_trades_per_day"]),
                "daily_pnl_r": daily_pnl_r,
                "max_daily_loss_r": float(rules["max_daily_loss_r"]),
                "consec_sl": consec_sl,
                "cooldown_remaining_sec": cooldown_remaining_sec,
                "news_locked": news_locked,
                "active_news_title": active_news_title,
                "htf_blocked": htf_blocked,
                "htf_bias": bias_u or "NEUTRAL",
            },
        }


def compute_edge_score(
    journal_entries: Sequence[Dict[str, Any]],
    *,
    max_drawdown_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Compute live `EdgeScore`:
      40% Rule Compliance + 35% Expectancy + 25% Drawdown Control
    """
    n = len(journal_entries)
    if n == 0:
        return {
            "edge_score": 65.0,
            "grade": "B",
            "compliance_score": 100.0,
            "expectancy_score": 50.0,
            "drawdown_control_score": 100.0,
            "rule_compliant_pct": 100.0,
            "avg_expectancy_r": 0.0,
            "max_drawdown_pct": 0.0,
            "total_trades": 0,
        }

    compliant_cnt = sum(1 for e in journal_entries if bool(e.get("rule_compliant", True)))
    rule_pct = (compliant_cnt / n) * 100.0
    avg_r = sum(float(e.get("realized_r") or 0.0) for e in journal_entries) / n

    # Expectancy component maps [-0.5R .. +1.5R] cleanly to [0 .. 100]
    exp_score = max(0.0, min(100.0, ((avg_r + 0.5) / 2.0) * 100.0))

    if max_drawdown_pct is not None:
        dd_pct = max(0.0, float(max_drawdown_pct))
    else:
        eq = 10000.0
        peak = eq
        max_dd = 0.0
        for e in sorted(journal_entries, key=lambda x: (int(x.get("closed_at") or 0), int(x.get("id") or 0))):
            eq += float(e.get("net_pnl") or 0.0)
            if eq > peak:
                peak = eq
            dd = ((peak - eq) / max(peak, 1.0)) * 100.0
            if dd > max_dd:
                max_dd = dd
        dd_pct = max_dd

    dd_ctrl = max(0.0, min(100.0, 100.0 - dd_pct * 4.0))
    edge = round(0.40 * rule_pct + 0.35 * exp_score + 0.25 * dd_ctrl, 1)
    grade = "A+" if edge >= 85 else ("A" if edge >= 75 else ("B" if edge >= 60 else ("C" if edge >= 45 else "D")))

    return {
        "edge_score": edge,
        "grade": grade,
        "compliance_score": round(rule_pct, 1),
        "expectancy_score": round(exp_score, 1),
        "drawdown_control_score": round(dd_ctrl, 1),
        "rule_compliant_pct": round(rule_pct, 1),
        "avg_expectancy_r": round(avg_r, 3),
        "max_drawdown_pct": round(dd_pct, 2),
        "total_trades": n,
    }


def generate_session_review(journal_entries: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Synthesize concise post-session review returning strictly:
      - `winning_pattern`
      - `costly_mistake`
      - `rule_for_next_session`
    """
    if not journal_entries:
        return {
            "winning_pattern": "Complete at least 1 settled trade to identify your highest-expectancy session + strategy edge.",
            "costly_mistake": "No settled losses recorded yet — maintain strict pre-session checklist discipline.",
            "rule_for_next_session": "Only execute setups aligned with 1H/4H trend after verifying all 4 TradeGuard checklist items.",
            "sample_size": 0,
        }

    # 1. Winning Pattern by (strategy, session)
    buckets: Dict[tuple[str, str], List[Dict[str, Any]]] = {}
    for e in journal_entries:
        key = (str(e.get("strategy") or "manual"), str(e.get("session") or "OFF_PEAK"))
        buckets.setdefault(key, []).append(e)

    best_k, best_items = max(
        buckets.items(),
        key=lambda kv: (sum(float(x.get("realized_r") or 0.0) for x in kv[1]), len(kv[1])),
    )
    best_wr = (sum(1 for x in best_items if float(x.get("net_pnl") or 0.0) > 0) / len(best_items)) * 100.0
    best_r = sum(float(x.get("realized_r") or 0.0) for x in best_items) / len(best_items)
    winning_pattern = (
        f"{best_k[0]} during {best_k[1]} delivered {best_wr:.0f}% WR at {best_r:+.2f}R avg across {len(best_items)} trade(s)."
    )

    # 2. Costly Mistake
    non_compliant = [e for e in journal_entries if not bool(e.get("rule_compliant", True)) and float(e.get("net_pnl") or 0.0) <= 0]
    losses = [e for e in journal_entries if float(e.get("net_pnl") or 0.0) < 0]
    if non_compliant:
        worst = min(non_compliant, key=lambda x: float(x.get("realized_r") or 0.0))
        costly_mistake = (
            f"Rule-breaking {worst['side']} {worst['symbol']} ({worst['emotion_tag']}) lost {abs(float(worst['realized_r'])):.2f}R."
        )
        next_rule = "Never bypass TradeGuard checklist or force entries outside HTF bias — pause 30m after any rule breach."
    elif losses:
        worst = min(losses, key=lambda x: float(x.get("realized_r") or 0.0))
        hi_mae = [x for x in losses if float(x.get("mae_r") or 0.0) >= 0.8]
        if hi_mae:
            costly_mistake = (
                f"Worst drawdown hit {worst['symbol']} {worst['side']} in {worst['session']} ({float(worst['realized_r']):+.2f}R, MAE {float(worst['mae_r']):.2f}R)."
            )
            next_rule = "Wait for internal sweep + M5/M15 closing confirmation inside POI before pulling the trigger."
        else:
            costly_mistake = (
                f"Largest loss occurred on {worst['strategy']} ({worst['symbol']} {worst['session']}): {float(worst['realized_r']):+.2f}R ({worst['exit_reason']})."
            )
            next_rule = "Cut size 50% in Ranging/Off-Peak conditions and enforce hard TP1 (+0.1R BE) locking."
    else:
        costly_mistake = "Zero losing trades this session — watch out for overconfidence sizing spikes next session."
        next_rule = "Keep risk locked at 1.0R base until both Bull Analyst and Bear Critic approve high-conviction setups."

    return {
        "winning_pattern": winning_pattern,
        "costly_mistake": costly_mistake,
        "rule_for_next_session": next_rule,
        "sample_size": len(journal_entries),
    }
