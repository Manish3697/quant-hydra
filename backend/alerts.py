"""
Quant Hydra — backend/alerts.py
===============================
TradingView-style SQLite-persisted Price & Indicator Alert Engine.

Supports:
  - `CROSSING`        ("Crossing"): price crosses target in either direction
  - `CROSSING_UP`     ("Crossing Up"): price crosses from below to >= target
  - `CROSSING_DOWN`   ("Crossing Down"): price crosses from above to <= target
  - `RP_SWEEP`        ("RP Sweep"): RP Liquidity Sweep detected on latest bar
  - `CONFLUENCE_75`   ("Confluence >= 75%"): Multi-signal confluence >= 75%
"""

from __future__ import annotations

import math
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import storage as _storage

ALERT_CONDITIONS: Tuple[str, ...] = (
    "CROSSING",
    "CROSSING_UP",
    "CROSSING_DOWN",
    "RP_SWEEP",
    "CONFLUENCE_75",
)

CONDITION_LABELS: Dict[str, str] = {
    "CROSSING": "Crossing",
    "CROSSING_UP": "Crossing Up",
    "CROSSING_DOWN": "Crossing Down",
    "RP_SWEEP": "RP Sweep",
    "CONFLUENCE_75": "Confluence >= 75%",
}

_CONDITION_ALIASES: Dict[str, str] = {
    "crossing": "CROSSING",
    "cross": "CROSSING",
    "crossing_up": "CROSSING_UP",
    "crossing up": "CROSSING_UP",
    "above": "CROSSING_UP",
    "up": "CROSSING_UP",
    "crossing_down": "CROSSING_DOWN",
    "crossing down": "CROSSING_DOWN",
    "below": "CROSSING_DOWN",
    "down": "CROSSING_DOWN",
    "rp_sweep": "RP_SWEEP",
    "rp sweep": "RP_SWEEP",
    "rp": "RP_SWEEP",
    "confluence_75": "CONFLUENCE_75",
    "confluence >= 75%": "CONFLUENCE_75",
    "confluence>=75%": "CONFLUENCE_75",
    "confluence": "CONFLUENCE_75",
}


def normalize_condition(raw: Optional[str]) -> str:
    """Normalize display labels or keys into canonical alert condition codes."""
    key = str(raw or "CROSSING").strip().lower()
    if key in _CONDITION_ALIASES:
        return _CONDITION_ALIASES[key]
    upper = key.upper()
    if upper in ALERT_CONDITIONS:
        return upper
    raise ValueError(f"Unsupported alert condition: '{raw}'. Valid: {', '.join(ALERT_CONDITIONS)}")


def is_indicator_condition(condition: str) -> bool:
    return condition in ("RP_SWEEP", "CONFLUENCE_75")


class AlertEngine:
    """SQLite-backed chart alert store and live crossing evaluator."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._explicit_db = Path(db_path) if db_path is not None else None
        self._prev_prices: Dict[str, float] = {}
        self._ensure_table()

    @property
    def db_path(self) -> Path:
        return self._explicit_db if self._explicit_db is not None else Path(_storage._SQLITE_DB)

    def _ensure_table(self) -> None:
        target = self.db_path
        target.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(target) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS chart_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    resolution TEXT NOT NULL DEFAULT '15m',
                    condition TEXT NOT NULL,
                    target_price REAL,
                    last_price REAL,
                    message TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT '#FF9800',
                    active INTEGER NOT NULL DEFAULT 1,
                    triggered INTEGER NOT NULL DEFAULT 0,
                    triggered_at INTEGER,
                    trigger_detail TEXT DEFAULT '',
                    created_at INTEGER NOT NULL
                )
            """)
            conn.commit()

    @staticmethod
    def _decode_row(row: sqlite3.Row) -> Dict[str, Any]:
        cond = str(row["condition"])
        tp = float(row["target_price"]) if row["target_price"] is not None else None
        direction: str = "above"
        if cond == "CROSSING_DOWN":
            direction = "below"
        elif cond == "CROSSING" and tp is not None and row["last_price"] is not None:
            direction = "above" if tp >= float(row["last_price"]) else "below"
        return {
            "id": int(row["id"]),
            "symbol": str(row["symbol"]).upper(),
            "resolution": str(row["resolution"] or "15m"),
            "condition": cond,
            "condition_label": CONDITION_LABELS.get(cond, cond),
            "target_price": round(tp, 6) if tp is not None else None,
            "price": round(tp, 6) if tp is not None else 0.0,
            "last_price": round(float(row["last_price"]), 6) if row["last_price"] is not None else None,
            "direction": direction,
            "message": str(row["message"] or ""),
            "label": str(row["message"] or CONDITION_LABELS.get(cond, cond)),
            "color": str(row["color"] or "#FF9800"),
            "active": bool(row["active"]),
            "triggered": bool(row["triggered"]),
            "triggered_at": int(row["triggered_at"]) if row["triggered_at"] is not None else None,
            "trigger_detail": str(row["trigger_detail"] or ""),
            "created_at": int(row["created_at"]),
        }

    def create_alert(
        self,
        *,
        symbol: str,
        condition: str = "CROSSING",
        target_price: Optional[float] = None,
        current_price: Optional[float] = None,
        resolution: str = "15m",
        message: str = "",
        color: Optional[str] = None,
    ) -> Dict[str, Any]:
        self._ensure_table()
        sym = str(symbol or "ETHUSD").strip().upper()
        cond = normalize_condition(condition)

        tp_val: Optional[float] = None
        if not is_indicator_condition(cond):
            if target_price is None or not math.isfinite(float(target_price)) or float(target_price) <= 0:
                raise ValueError("Price alerts require a finite positive `target_price`.")
            tp_val = round(float(target_price), 6)
        elif target_price is not None and math.isfinite(float(target_price)) and float(target_price) > 0:
            tp_val = round(float(target_price), 6)

        lp_val: Optional[float] = None
        if current_price is not None and math.isfinite(float(current_price)) and float(current_price) > 0:
            lp_val = round(float(current_price), 6)
            self._prev_prices[sym] = lp_val
        elif sym in self._prev_prices:
            lp_val = self._prev_prices[sym]

        default_col = "#2962FF" if is_indicator_condition(cond) else "#FF9800"
        col = str(color).strip() if color else default_col
        msg = str(message or "").strip()
        if not msg:
            if tp_val is not None and not is_indicator_condition(cond):
                msg = f"{sym} {CONDITION_LABELS[cond]} ${tp_val:,.2f}"
            else:
                msg = f"{sym} {CONDITION_LABELS[cond]}"

        now_ts = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(
                """INSERT INTO chart_alerts
                   (symbol, resolution, condition, target_price, last_price, message, color, active, triggered, created_at)
                   VALUES (?,?,?,?,?,?,?,1,0,?)""",
                (sym, str(resolution or "15m"), cond, tp_val, lp_val, msg, col, now_ts),
            )
            aid = int(cur.lastrowid)
            conn.commit()
            row = conn.execute("SELECT * FROM chart_alerts WHERE id=?", (aid,)).fetchone()
        return self._decode_row(row)

    def list_alerts(
        self,
        *,
        symbol: Optional[str] = None,
        active_only: bool = False,
    ) -> List[Dict[str, Any]]:
        self._ensure_table()
        clauses: List[str] = []
        params: List[Any] = []
        if symbol:
            clauses.append("symbol=?")
            params.append(str(symbol).strip().upper())
        if active_only:
            clauses.append("active=1 AND triggered=0")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"SELECT * FROM chart_alerts {where_sql} ORDER BY triggered ASC, created_at DESC, id DESC",
                params,
            ).fetchall()
        return [self._decode_row(r) for r in rows]

    def rearm_alert(self, alert_id: int, current_price: Optional[float] = None) -> Optional[Dict[str, Any]]:
        self._ensure_table()
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM chart_alerts WHERE id=?", (int(alert_id),)).fetchone()
            if row is None:
                return None
            sym = str(row["symbol"]).upper()
            lp = (
                round(float(current_price), 6)
                if current_price is not None and math.isfinite(float(current_price)) and float(current_price) > 0
                else self._prev_prices.get(sym, row["last_price"])
            )
            conn.execute(
                "UPDATE chart_alerts SET active=1, triggered=0, triggered_at=NULL, trigger_detail='', last_price=? WHERE id=?",
                (lp, int(alert_id)),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM chart_alerts WHERE id=?", (int(alert_id),)).fetchone()
        return self._decode_row(updated) if updated is not None else None

    def delete_alert(self, alert_id: int) -> bool:
        self._ensure_table()
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute("DELETE FROM chart_alerts WHERE id=?", (int(alert_id),))
            conn.commit()
            return cur.rowcount > 0

    def evaluate_live_tick(
        self,
        *,
        symbol: str,
        live_price: Optional[float] = None,
        resolution: str = "15m",
        rp_sweep_active: bool = False,
        confluence_pct: Optional[float] = None,
        now_ts: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        """
        Evaluate active alerts for `symbol` against incoming tick/indicator state.
        Marks fired alerts in SQLite immediately so each alert fires at most once
        until explicitly re-armed.
        """
        self._ensure_table()
        sym = str(symbol or "").strip().upper()
        if not sym:
            return []

        px: Optional[float] = None
        if live_price is not None and math.isfinite(float(live_price)) and float(live_price) > 0:
            px = float(live_price)

        now_s = int(now_ts if now_ts is not None else time.time())
        prev_mem = self._prev_prices.get(sym)

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM chart_alerts WHERE symbol=? AND active=1 AND triggered=0 ORDER BY id ASC",
                (sym,),
            ).fetchall()

            fired: List[Dict[str, Any]] = []
            for r in rows:
                cond = str(r["condition"])
                tp = float(r["target_price"]) if r["target_price"] is not None else None
                base_prev = prev_mem if prev_mem is not None else (
                    float(r["last_price"]) if r["last_price"] is not None else None
                )
                matched = False
                detail = ""

                if cond in ("CROSSING", "CROSSING_UP", "CROSSING_DOWN") and px is not None and tp is not None:
                    if base_prev is None:
                        # Seed baseline on very first tick so crossing checks segment transition cleanly
                        conn.execute("UPDATE chart_alerts SET last_price=? WHERE id=?", (px, int(r["id"])))
                        continue
                    crossed_up = base_prev < tp <= px
                    crossed_down = base_prev > tp >= px
                    if cond == "CROSSING_UP" and crossed_up:
                        matched = True
                        detail = f"Crossed Up ${tp:,.2f} (prev ${base_prev:,.2f} → ${px:,.2f})"
                    elif cond == "CROSSING_DOWN" and crossed_down:
                        matched = True
                        detail = f"Crossed Down ${tp:,.2f} (prev ${base_prev:,.2f} → ${px:,.2f})"
                    elif cond == "CROSSING" and (crossed_up or crossed_down):
                        matched = True
                        dir_txt = "Up" if crossed_up else "Down"
                        detail = f"Crossed {dir_txt} ${tp:,.2f} (live ${px:,.2f})"

                elif cond == "RP_SWEEP" and rp_sweep_active:
                    matched = True
                    detail = f"RP Liquidity Sweep active on {sym} ({resolution})"

                elif cond == "CONFLUENCE_75" and confluence_pct is not None and float(confluence_pct) >= 75.0:
                    matched = True
                    detail = f"Confluence {float(confluence_pct):.1f}% >= 75% on {sym}"

                if matched:
                    conn.execute(
                        "UPDATE chart_alerts SET active=0, triggered=1, triggered_at=?, trigger_detail=?, last_price=? WHERE id=?",
                        (now_s, detail, px if px is not None else r["last_price"], int(r["id"])),
                    )
                    updated = conn.execute("SELECT * FROM chart_alerts WHERE id=?", (int(r["id"]),)).fetchone()
                    if updated is not None:
                        fired.append(self._decode_row(updated))

            conn.commit()

        if px is not None:
            self._prev_prices[sym] = px
        return fired
