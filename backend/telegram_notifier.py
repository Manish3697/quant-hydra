"""
Quant Hydra — backend/telegram_notifier.py
==========================================
Human-friendly HTML (`parse_mode="HTML"`) Telegram alert formatter and async
dispatcher for trading signals, chart price/confluence triggers, and daily
24-hour performance summaries.

Safety guarantees:
  - Escapes `<`, `>`, `&` in all dynamic strings via `escape_html`.
  - Strips raw internal code/pipe tokens into readable plain English.
  - Falls back to structured local logging cleanly when `.env` lacks credentials.
"""

from __future__ import annotations

import html
import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv

from backend.news_calendar import get_red_folder_calendar

logger = logging.getLogger(__name__)

_IST_TZ = timezone(timedelta(hours=5, minutes=30))

STRATEGY_HUMAN_NAMES: Dict[str, str] = {
    "rp-strategy": "RP Liquidity Sweep & ORB",
    "qhs-strategy": "QHS Strategy (LuxAlgo TL + Liq + FVG)",
    "trend_liquidity_sweep": "RP Liquidity Sweep & ORB",
    "brad-goh-market-structure": "Brad Goh Market Structure",
    "session-orb": "London & NY Session ORB",
    "retracement_finder": "Retracement Finder (Fib OTE + FVG)",
    "tori-trendlines": "Tori Trendlines",
    "validated-sd": "Validated Supply & Demand",
    "liquidity-targeting": "Liquidity Pool Targeting",
    "wyckoff-cycle": "Wyckoff Spring & Upthrust",
    "donchian-breakout": "Donchian Channel Breakout",
    "trend-join": "Multi-EMA Trend Join",
}


def escape_html(value: Any) -> str:
    """Escape HTML special characters (`&`, `<`, `>`) for Telegram `parse_mode='HTML'`."""
    if value is None:
        return ""
    return html.escape(str(value), quote=False)


def humanize_strategy_name(strategy_id: Optional[str]) -> str:
    """Translate internal strategy IDs to plain-English labels."""
    raw = str(strategy_id or "rp-strategy").strip()
    key = raw.lower()
    if key in STRATEGY_HUMAN_NAMES:
        return STRATEGY_HUMAN_NAMES[key]
    return raw.replace("_", " ").replace("-", " ").title()


def clean_plain_english(text: Any) -> str:
    """Normalize raw pipe/code strings into smooth plain-English clauses."""
    s = str(text or "").strip()
    if not s:
        return ""
    # Replace pipe delimiters and underscores cleanly
    parts = [p.strip() for p in s.split("|") if p.strip()]
    joined = " · ".join(parts)
    joined = joined.replace("->", "→").replace("_", " ")
    return " ".join(joined.split())


def format_symbol_price(price: Any, symbol: str = "ETHUSD") -> str:
    """Format asset price cleanly without NaN."""
    try:
        val = float(price)
    except (TypeError, ValueError):
        return "N/A"
    if not math.isfinite(val) or val <= 0:
        return "N/A"
    sym = str(symbol or "").upper()
    decimals = 4 if (sym in ("XRPUSD", "ZECUSD") or val < 20.0) else 2
    return f"${val:,.{decimals}f}"


def resolve_red_folder_news_status(
    news_payload: Optional[Dict[str, Any]] = None,
    explicit_status: Optional[str] = None,
) -> str:
    """Return concise human-readable Red Folder economic news status in IST."""
    if explicit_status and str(explicit_status).strip():
        return clean_plain_english(explicit_status)

    payload = news_payload
    if payload is None:
        try:
            payload = get_red_folder_calendar(currencies=("USD",))
        except Exception:
            payload = None

    if not isinstance(payload, dict):
        return "✅ Clear (No USD high-impact news in ±15m)"

    if payload.get("is_danger_window"):
        ev = payload.get("active_danger_event") or payload.get("next_event") or {}
        title = str(ev.get("title") or "High-Impact USD Release")
        ccy = str(ev.get("country") or ev.get("currency") or "USD").upper()
        mins = ev.get("minutes_until")
        timing = f" ({abs(float(mins)):.0f}m window)" if isinstance(mins, (int, float)) else ""
        return f"⚠️ Active Red Folder Window: {ccy} {title}{timing}"

    nxt = payload.get("next_event")
    if isinstance(nxt, dict):
        title = str(nxt.get("title") or "High-Impact Release")
        ccy = str(nxt.get("country") or nxt.get("currency") or "USD").upper()
        mins = nxt.get("minutes_until")
        ist_lbl = str(nxt.get("time_ist") or "")
        if isinstance(mins, (int, float)) and 0 <= float(mins) <= 90:
            return f"🟡 Caution: {ccy} {title} in {float(mins):.0f}m ({ist_lbl})"
        when = f" at {ist_lbl}" if ist_lbl else ""
        return f"✅ Clear (±15m) · Next: {ccy} {title}{when}"

    return "✅ Clear — No Red Folder USD news nearby"


def format_signal_alert_html(
    *,
    symbol: str,
    resolution: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    strategy: str = "rp-strategy",
    tp1_price: Optional[float] = None,
    tp2_price: Optional[float] = None,
    tp3_price: Optional[float] = None,
    confluence_score: Optional[float] = None,
    alpha_score: Optional[float] = None,
    reason: str = "",
    news_status: Optional[str] = None,
    news_payload: Optional[Dict[str, Any]] = None,
    lot_summary: str = "",
) -> str:
    """
    Build a human-friendly HTML Telegram message for a trade signal with:
      🟢 LONG / 🔴 SHORT, symbol/timeframe, 🎯 Entry, 🛑 SL, 💰 TP1 & TP2,
      🧠 Plain-English Reason (strategy + confluence score), and 📰 News Status.
    """
    sym = str(symbol or "ETHUSD").upper()
    tf = str(resolution or "15m")
    side_u = str(side or "LONG").upper()
    is_long = side_u in ("LONG", "BUY", "BULLISH")
    dir_badge = "🟢 LONG" if is_long else "🔴 SHORT"
    direction_sign = 1.0 if is_long else -1.0

    ep = float(entry_price or 0.0)
    sl = float(stop_loss or 0.0)
    tp_main = float(take_profit or 0.0)
    risk_dist = abs(ep - sl) if (ep > 0 and sl > 0 and abs(ep - sl) > 1e-9) else max(ep * 0.01, 0.01)

    if tp1_price is None or not math.isfinite(float(tp1_price)) or float(tp1_price) <= 0:
        tp1_val = ep + direction_sign * (2.0 * risk_dist) if ep > 0 else tp_main
    else:
        tp1_val = float(tp1_price)

    if tp2_price is None or not math.isfinite(float(tp2_price)) or float(tp2_price) <= 0:
        if tp_main > 0 and abs(tp_main - tp1_val) > (0.25 * risk_dist):
            tp2_val = tp_main
        else:
            tp2_val = ep + direction_sign * (3.0 * risk_dist) if ep > 0 else tp_main
    else:
        tp2_val = float(tp2_price)

    sl_pct = (abs(ep - sl) / ep * 100.0) if ep > 0 and sl > 0 else 0.0
    tp1_r = abs(tp1_val - ep) / risk_dist if risk_dist > 0 else 2.0
    tp2_r = abs(tp2_val - ep) / risk_dist if risk_dist > 0 else 3.0

    strat_label = humanize_strategy_name(strategy)
    conf_val = confluence_score if confluence_score is not None else alpha_score
    conf_num = float(conf_val) if (conf_val is not None and math.isfinite(float(conf_val))) else 70.0
    conf_num = max(0.0, min(100.0, conf_num))

    plain_reason = clean_plain_english(reason) or (
        f"Aligned setup detected by {strat_label} with structural confirmation."
    )
    resolved_news = resolve_red_folder_news_status(news_payload=news_payload, explicit_status=news_status)

    tp_line = (
        f"💰 <b>TP1 &amp; TP2:</b> "
        f"{escape_html(format_symbol_price(tp1_val, sym))} ({tp1_r:.1f}R · 50% exit, SL → BE) "
        f"· {escape_html(format_symbol_price(tp2_val, sym))} ({tp2_r:.1f}R · 30%)"
    )
    if tp3_price is not None and math.isfinite(float(tp3_price)) and float(tp3_price) > 0:
        tp3_r = abs(float(tp3_price) - ep) / risk_dist if risk_dist > 0 else 4.0
        tp_line += f" · Runner {escape_html(format_symbol_price(tp3_price, sym))} ({tp3_r:.1f}R)"

    lines = [
        f"<b>{dir_badge} · {escape_html(sym)} ({escape_html(tf)})</b>",
        f"🎯 <b>Entry:</b> {escape_html(format_symbol_price(ep, sym))}",
        f"🛑 <b>SL:</b> {escape_html(format_symbol_price(sl, sym))} ({sl_pct:.2f}% risk)",
        tp_line,
        (
            f"🧠 <b>Reason:</b> {escape_html(strat_label)} "
            f"(Confluence {conf_num:.0f}%)\n"
            f"<i>{escape_html(plain_reason)}</i>"
        ),
        f"📰 <b>Red Folder News:</b> {escape_html(resolved_news)}",
    ]
    if lot_summary and str(lot_summary).strip():
        lines.append(f"⚖️ <b>Sizing:</b> {escape_html(clean_plain_english(lot_summary))}")
    lines.append(f"🕒 <i>{datetime.now(_IST_TZ).strftime('%d %b %Y, %H:%M IST')}</i>")
    return "\n".join(lines)


def format_trigger_alert_html(
    *,
    symbol: str,
    condition: str = "CROSSING",
    resolution: str = "15m",
    trigger_price: Optional[float] = None,
    target_price: Optional[float] = None,
    description: str = "",
    triggered_at: Optional[int] = None,
) -> str:
    """
    Build a human-friendly HTML Telegram message for triggered chart alerts:
      🔔 PRICE ALERT or ⚡ CONFLUENCE ALERT with plain-English context.
    """
    sym = str(symbol or "ETHUSD").upper()
    tf = str(resolution or "15m")
    cond_u = str(condition or "CROSSING").strip().upper()
    is_confluence = cond_u in ("CONFLUENCE_75", "RP_SWEEP", "CONFLUENCE_ALERT") or (
        "CONFLUENCE" in cond_u or "SWEEP" in cond_u
    )

    if is_confluence:
        header = f"⚡ <b>CONFLUENCE ALERT · {escape_html(sym)} ({escape_html(tf)})</b>"
        if cond_u == "CONFLUENCE_75":
            cond_desc = "Multi-signal confluence probability climbed to 75% or higher."
        elif cond_u == "RP_SWEEP":
            cond_desc = "RP liquidity sweep triggered around a key high/low pool."
        else:
            cond_desc = clean_plain_english(description) or "High-conviction confluence trigger detected."
    else:
        header = f"🔔 <b>PRICE ALERT · {escape_html(sym)} ({escape_html(tf)})</b>"
        target_str = format_symbol_price(target_price, sym) if target_price else ""
        if cond_u in ("CROSSING_UP", "ABOVE", "UP"):
            cond_desc = f"Price broke above your {target_str} level." if target_str else "Price crossed upward."
        elif cond_u in ("CROSSING_DOWN", "BELOW", "DOWN"):
            cond_desc = f"Price broke below your {target_str} level." if target_str else "Price crossed downward."
        else:
            cond_desc = f"Price crossed your {target_str} alert level." if target_str else "Price level crossed."

    note_clean = clean_plain_english(description)
    ts_val = int(triggered_at if triggered_at is not None else time.time())
    ist_str = datetime.fromtimestamp(ts_val, tz=_IST_TZ).strftime("%d %b %Y, %H:%M:%S IST")

    lines = [header, f"🧠 <b>What Happened:</b> {escape_html(cond_desc)}"]
    if trigger_price is not None and math.isfinite(float(trigger_price)) and float(trigger_price) > 0:
        lines.append(f"💵 <b>Live Price:</b> {escape_html(format_symbol_price(trigger_price, sym))}")
    if note_clean and note_clean.lower() not in cond_desc.lower():
        lines.append(f"📝 <b>Note:</b> {escape_html(note_clean)}")
    lines.append(f"🕒 <i>{escape_html(ist_str)}</i>")
    return "\n".join(lines)


def format_system_alert_html(
    event_type: str,
    title: str,
    details: Optional[Dict[str, Any]] = None,
) -> str:
    """Format generic operational alerts as clean HTML (never raw `[Code · PIPE]` text)."""
    ev_u = str(event_type or "ALERT").strip().upper()
    emoji_map = {
        "TEST_ALERT": "✅",
        "RISK_KILL_SWITCH": "🛑",
        "TAKE_PROFIT_HIT": "💰",
        "STOP_LOSS_HIT": "🛑",
        "VIRTUAL_LIQUIDATION": "⚠️",
        "NEW_PAPER_ENTRY": "📌",
        "DAILY_REPORT": "📊",
    }
    badge = emoji_map.get(ev_u, "📣")
    readable_type = clean_plain_english(ev_u.replace("_", " ").title())
    lines = [f"<b>{badge} {escape_html(readable_type)}</b>", f"<b>{escape_html(clean_plain_english(title))}</b>"]
    if details:
        for k, v in details.items():
            if str(k).startswith("_"):
                continue
            key_clean = clean_plain_english(str(k).replace("_", " "))
            val_clean = clean_plain_english(v)
            if val_clean:
                lines.append(f"• <b>{escape_html(key_clean)}:</b> {escape_html(val_clean)}")
    return "\n".join(lines)


class TelegramNotifier:
    """Async HTML-formatted Telegram notifier with local fallback logging."""

    def __init__(self) -> None:
        load_dotenv(override=False)
        self.token: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        self._init_token: str = self.token
        self._init_chat_id: str = self.chat_id
        self.alert_history: List[Dict[str, Any]] = []

    @property
    def is_configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def _reload_env(self) -> None:
        if (self._init_token and not self.token) or (self._init_chat_id and not self.chat_id):
            return
        load_dotenv(override=True)
        self.token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    async def send_html(
        self,
        html_text: str,
        *,
        event_type: str = "INFO",
        title: str = "",
    ) -> Dict[str, Any]:
        """Deliver pre-escaped HTML message with `parse_mode='HTML'` to Telegram."""
        self._reload_env()
        record: Dict[str, Any] = {
            "ts": int(time.time()),
            "event_type": event_type,
            "title": title,
            "text": html_text,
            "parse_mode": "HTML",
            "delivered": False,
        }

        if not self.is_configured:
            logger.info("Telegram HTML alert (local log only — .env not configured):\n%s", html_text)
            self.alert_history.append(record)
            self.alert_history = self.alert_history[-50:]
            return {
                "configured": False,
                "sent": False,
                "parse_mode": "HTML",
                "preview_html": html_text,
                "message": "Logged locally (set TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID in .env to enable push).",
                "setup_instructions": "Create a .env file in project root with TELEGRAM_BOT_TOKEN=... and TELEGRAM_CHAT_ID=...",
            }

        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(
                    url,
                    json={
                        "chat_id": self.chat_id,
                        "text": html_text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                )
                resp.raise_for_status()
            record["delivered"] = True
            self.alert_history.append(record)
            self.alert_history = self.alert_history[-50:]
            return {
                "configured": True,
                "sent": True,
                "parse_mode": "HTML",
                "preview_html": html_text,
                "message": "Telegram HTML alert delivered.",
                "setup_instructions": "",
            }
        except Exception as exc:
            logger.warning("Telegram HTML delivery failed: %s", exc)
            self.alert_history.append(record)
            self.alert_history = self.alert_history[-50:]
            return {
                "configured": True,
                "sent": False,
                "parse_mode": "HTML",
                "preview_html": html_text,
                "message": f"Telegram request failed: {exc}",
                "setup_instructions": "Verify TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env",
            }

    async def send_signal_alert(
        self,
        *,
        symbol: str,
        resolution: str,
        side: str,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        strategy: str = "rp-strategy",
        tp1_price: Optional[float] = None,
        tp2_price: Optional[float] = None,
        tp3_price: Optional[float] = None,
        confluence_score: Optional[float] = None,
        alpha_score: Optional[float] = None,
        reason: str = "",
        news_status: Optional[str] = None,
        news_payload: Optional[Dict[str, Any]] = None,
        lot_summary: str = "",
    ) -> Dict[str, Any]:
        html_msg = format_signal_alert_html(
            symbol=symbol,
            resolution=resolution,
            side=side,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            strategy=strategy,
            tp1_price=tp1_price,
            tp2_price=tp2_price,
            tp3_price=tp3_price,
            confluence_score=confluence_score,
            alpha_score=alpha_score,
            reason=reason,
            news_status=news_status,
            news_payload=news_payload,
            lot_summary=lot_summary,
        )
        return await self.send_html(html_msg, event_type="LIVE_SIGNAL", title=f"{symbol.upper()} {side.upper()}")

    async def send_trigger_alert(
        self,
        *,
        symbol: str,
        condition: str = "CROSSING",
        resolution: str = "15m",
        trigger_price: Optional[float] = None,
        target_price: Optional[float] = None,
        description: str = "",
        triggered_at: Optional[int] = None,
    ) -> Dict[str, Any]:
        html_msg = format_trigger_alert_html(
            symbol=symbol,
            condition=condition,
            resolution=resolution,
            trigger_price=trigger_price,
            target_price=target_price,
            description=description,
            triggered_at=triggered_at,
        )
        cond_u = str(condition or "").upper()
        ev_type = "CONFLUENCE_ALERT" if ("CONFLUENCE" in cond_u or "SWEEP" in cond_u) else "PRICE_ALERT"
        return await self.send_html(html_msg, event_type=ev_type, title=f"{symbol.upper()} {cond_u}")

    async def send_daily_report(self, report_html: str) -> Dict[str, Any]:
        return await self.send_html(report_html, event_type="DAILY_REPORT", title="24h Daily Summary Report")

    async def send_alert(
        self,
        event_type: str,
        title: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Backward-compatible dispatcher translating structured dicts into HTML emoji alerts."""
        d = details or {}
        if isinstance(d.get("_html"), str) and d["_html"].strip():
            return await self.send_html(d["_html"], event_type=event_type, title=title)

        ev_u = str(event_type or "").strip().upper()
        if ev_u in ("CHART_ALERT", "PRICE_ALERT", "CONFLUENCE_ALERT"):
            sym_fallback = title.split()[0] if title and title.split() else "ETHUSD"
            html_msg = format_trigger_alert_html(
                symbol=str(d.get("_symbol") or d.get("symbol") or sym_fallback),
                condition=str(d.get("_condition") or d.get("condition") or ev_u),
                resolution=str(d.get("_resolution") or d.get("resolution") or "15m"),
                trigger_price=d.get("price"),
                target_price=d.get("_target_price"),
                description=str(d.get("detail") or d.get("message") or title),
            )
            return await self.send_html(html_msg, event_type=ev_u, title=title)

        if ev_u == "LIVE_SIGNAL" and "_signal_meta" in d and isinstance(d["_signal_meta"], dict):
            sm = d["_signal_meta"]
            return await self.send_signal_alert(
                symbol=str(sm.get("symbol", "ETHUSD")),
                resolution=str(sm.get("resolution", "15m")),
                side=str(sm.get("side", "LONG")),
                entry_price=float(sm.get("entry_price", 0.0)),
                stop_loss=float(sm.get("stop_loss", 0.0)),
                take_profit=float(sm.get("take_profit", 0.0)),
                strategy=str(sm.get("strategy", "rp-strategy")),
                tp1_price=sm.get("tp1_price"),
                tp2_price=sm.get("tp2_price"),
                tp3_price=sm.get("tp3_price"),
                confluence_score=sm.get("confluence_score"),
                alpha_score=sm.get("alpha_score"),
                reason=str(sm.get("reason", "")),
                news_status=sm.get("news_status"),
                lot_summary=str(sm.get("lot_summary", "")),
            )

        html_msg = format_system_alert_html(event_type, title, d)
        return await self.send_html(html_msg, event_type=event_type, title=title)

    async def send_test_alert(self) -> Dict[str, Any]:
        return await self.send_alert(
            "TEST_ALERT",
            "Quant Hydra Alert Pipeline Online",
            {
                "Status": "Operational",
                "Format": "HTML Emoji Templates Active",
                "Schedule": "Daily 24h Summary at 08:00 IST",
            },
        )
