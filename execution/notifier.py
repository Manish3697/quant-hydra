"""
Quant Hydra — execution/notifier.py
===================================
Persistent SQLite-deduplicated Telegram signal notifier wrapping `TelegramAlertBot`
so server restarts, file reloads, and backtest/API reads never cause historical bursts.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from backend.telegram_notifier import (
    TelegramNotifier,
    clean_plain_english,
    humanize_strategy_name,
    resolve_red_folder_news_status,
)
from core.storage import (
    get_notification_checkpoint,
    is_strategy_promoted_sync,
    record_shadow_research_sync,
    set_notification_checkpoint,
)
from core.strategies.base import TradeSignal
from notifications.telegram_bot import TelegramAlertBot

logger = logging.getLogger(__name__)


def format_consensus_signal_alert(
    symbol: str,
    resolution: str,
    signal: TradeSignal,
    consensus: Dict[str, Any],
) -> tuple[str, Dict[str, Any]]:
    """Format consensus metadata + plain-English signal details for Telegram HTML dispatch."""
    kronos = consensus.get("kronos") or {}
    swarm = consensus.get("swarm") or {}
    committee = consensus.get("committee") or {}
    meta = dict(getattr(signal, "metadata", None) or {})

    strat = signal.strategy or consensus.get("strategy") or "rp-strategy"
    strat_label = humanize_strategy_name(strat)
    alpha_score = int(getattr(signal, "alpha_score", 50) or 50)
    conf_score = consensus.get("confluence_pct")
    if conf_score is None:
        p_tp_raw = kronos.get("tp_before_sl_prob")
        conf_score = round(float(p_tp_raw) * 100.0, 1) if isinstance(p_tp_raw, (int, float)) else float(alpha_score)
    p_tp = float(kronos.get("tp_before_sl_prob", 0.5)) * 100.0
    squeeze = int(swarm.get("squeeze_score", 0))
    dominant = str(swarm.get("dominant_cohort", "Balanced"))
    verdict = str(committee.get("committee_verdict", "APPROVED"))
    rec_risk = float(committee.get("recommended_risk_pct", 0.5))
    bull = int(committee.get("bull_score", 0))
    bear = int(committee.get("bear_score", 0))

    sym = symbol.upper()
    dir_badge = "🟢 LONG" if str(signal.side).upper() == "LONG" else "🔴 SHORT"
    title = f"{dir_badge} · {sym} ({resolution}) — {strat_label}"
    trend_tier = str(consensus.get("trend_tier") or committee.get("trend_tier") or "MAJOR_ALIGNED_PULLBACK")
    trust_grade = str(consensus.get("trust_grade") or "RESEARCH SHADOW")
    trust_score = int(consensus.get("trust_score") or 0)
    lot_label = str(consensus.get("lot_scale_label") or "STANDARD LOT (PULLBACK)")
    rec_lots = float(consensus.get("recommended_lots") or 0.0)
    risk_usd = float(consensus.get("risk_usd") or 0.0)
    risk_inr = float(consensus.get("risk_inr") or 0.0)
    risk_pct = float(consensus.get("allocated_risk_pct") or rec_risk)
    news_status = resolve_red_folder_news_status(news_payload=consensus.get("news"))
    lot_summary = f"{lot_label} · {rec_lots:.2f} Lots (${risk_usd:.2f} / ₹{risk_inr:.0f} at {risk_pct:.2f}%)"
    plain_thesis = clean_plain_english(signal.human_summary or signal.reason)

    details: Dict[str, Any] = {
        "Strategy": strat_label,
        "Trust Proof": f"{trust_grade} ({trust_score}/100)",
        "Trend Tier": clean_plain_english(trend_tier),
        "Lot Allocation": lot_summary,
        "Alpha Score": f"{alpha_score}/100",
        "Kronos P(TP)": f"{p_tp:.1f}% ({kronos.get('forecast_regime', 'N/A')})",
        "MiroFish Squeeze": f"{squeeze:+d} ({dominant})",
        "Bull / Bear": f"{bull} vs {bear} → {verdict} ({rec_risk:.2f}% risk)",
        "Confluence": f"{float(conf_score):.0f}% (Kronos TP prob {p_tp:.1f}%)",
        "Entry": f"${signal.entry_price:.4f}" if sym in ("XRPUSD", "ZECUSD") else f"${signal.entry_price:.2f}",
        "Stop-Loss": f"${signal.stop_loss:.4f}" if sym in ("XRPUSD", "ZECUSD") else f"${signal.stop_loss:.2f}",
        "Take-Profit": f"${signal.take_profit:.4f}" if sym in ("XRPUSD", "ZECUSD") else f"${signal.take_profit:.2f}",
        "Reason": plain_thesis,
        "News Status": news_status,
        "_signal_meta": {
            "symbol": sym,
            "resolution": resolution,
            "side": signal.side,
            "entry_price": float(signal.entry_price),
            "stop_loss": float(signal.stop_loss),
            "take_profit": float(signal.take_profit),
            "strategy": strat,
            "tp1_price": meta.get("tp1_price"),
            "tp2_price": meta.get("tp2_price"),
            "tp3_price": meta.get("tp3_price"),
            "confluence_score": float(conf_score),
            "alpha_score": float(alpha_score),
            "reason": plain_thesis,
            "news_status": news_status,
            "lot_summary": lot_summary,
        },
    }
    return title, details


class LiveSignalNotifier:
    """
    Coordinates strict per-(symbol, resolution, strategy) SQLite checkpointing
    and statistical promotion gating before transmitting live alerts to Telegram.
    """

    def __init__(
        self,
        bot: Optional[TelegramNotifier] = None,
        db_path: Optional[Path] = None,
    ) -> None:
        self.bot = bot or TelegramAlertBot()
        self.db_path = db_path

    async def notify_if_new(
        self,
        *,
        symbol: str,
        resolution: str,
        signal: TradeSignal,
        consensus: Dict[str, Any],
        server_boot_ts: int,
        require_promotion: bool = False,
    ) -> Dict[str, Any]:
        """
        Emit at most ONE Telegram alert if `signal_bar_ts` is strictly newer than the
        persisted checkpoint and within `[server_boot_ts - 900, +inf)`.
        When `require_promotion=True`, unpromoted strategies are logged as
        `SHADOW_RESEARCH` in SQLite and never trigger Telegram alerts.
        """
        sym = symbol.upper()
        strat = signal.strategy or str(consensus.get("strategy") or "rp-strategy")
        bar_ts = int(signal.timestamp)

        if require_promotion and not is_strategy_promoted_sync(sym, strat, db_path=self.db_path):
            trend_tier = str(consensus.get("trend_tier") or "UNCLASSIFIED")
            record_shadow_research_sync(
                symbol=sym,
                strategy_id=strat,
                side=signal.side,
                entry_price=float(signal.entry_price),
                stop_loss=float(signal.stop_loss),
                take_profit=float(signal.take_profit),
                rr_ratio=float(signal.risk_reward),
                trend_tier=trend_tier,
                reason=signal.reason,
                bar_ts=bar_ts,
                db_path=self.db_path,
            )
            return {
                "sent": False,
                "reason": "SHADOW_RESEARCH",
                "promoted_to_live": False,
                "bar_ts": bar_ts,
                "strategy": strat,
                "symbol": sym,
            }

        last_ts = await get_notification_checkpoint(sym, resolution, strat, db_path=self.db_path)
        if last_ts is not None and bar_ts <= last_ts:
            return {"sent": False, "reason": "already_notified", "bar_ts": bar_ts, "checkpoint": last_ts}

        if bar_ts < (int(server_boot_ts) - 900):
            # Advance checkpoint cleanly so this historical signal is never re-evaluated
            await set_notification_checkpoint(sym, resolution, strat, bar_ts, db_path=self.db_path)
            return {"sent": False, "reason": "historical_signal", "bar_ts": bar_ts}

        # Persist checkpoint BEFORE network HTTP call so concurrent loops cannot duplicate
        await set_notification_checkpoint(sym, resolution, strat, bar_ts, db_path=self.db_path)

        title, details = format_consensus_signal_alert(sym, resolution, signal, consensus)
        res = await self.bot.send_alert("LIVE_SIGNAL", title, details)
        return {**res, "promoted_to_live": True, "bar_ts": bar_ts, "strategy": strat, "symbol": sym}


__all__ = [
    "TelegramAlertBot",
    "LiveSignalNotifier",
    "format_consensus_signal_alert",
]
