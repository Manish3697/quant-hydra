"""
Quant Hydra — notifications/telegram_bot.py
===========================================
Backward-compatible Telegram Bot wrapper delegating directly to
`backend.telegram_notifier.TelegramNotifier` (with `parse_mode="HTML"`).
"""

from __future__ import annotations

from backend.telegram_notifier import TelegramNotifier


class TelegramAlertBot(TelegramNotifier):
    """Async Telegram HTML notifier inheriting `TelegramNotifier`."""

    pass
