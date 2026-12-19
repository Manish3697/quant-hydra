"""
Quant Hydra — core/storage.py
==============================
Saves OHLCV candles to Parquet (via pandas + pyarrow).
Saves market snapshots and event logs to SQLite (via aiosqlite).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import aiosqlite
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from core.config import cfg

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _resolve_repo_path(raw: str | Path) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (_PROJECT_ROOT / p)


_PARQUET_DIR = _resolve_repo_path(cfg["data"]["parquet_dir"])
_SQLITE_DB = _resolve_repo_path(cfg["data"]["sqlite_db"])

# ---------------------------------------------------------------------------
# Parquet helpers
# ---------------------------------------------------------------------------

def _parquet_path(symbol: str, resolution: str) -> Path:
    _PARQUET_DIR.mkdir(parents=True, exist_ok=True)
    return _PARQUET_DIR / f"{symbol}_{resolution}.parquet"


def _enriched_parquet_path(symbol: str, resolution: str) -> Path:
    enr_dir = _PARQUET_DIR / "parquet"
    enr_dir.mkdir(parents=True, exist_ok=True)
    return enr_dir / f"{symbol}_{resolution}.parquet"


def candles_to_df(candles: List[Dict[str, Any]]) -> pd.DataFrame:
    """Convert raw API candle dicts to a typed DataFrame."""
    if not candles:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume", "datetime"])

    df = pd.DataFrame(candles)

    # Normalize column names from Delta response
    rename = {
        "time": "time",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "volume": "volume",
    }
    # Keep only canonical columns that exist
    cols = {k: v for k, v in rename.items() if k in df.columns}
    df = df.rename(columns=cols)[[c for c in rename.values() if c in df.columns]]

    # Cast to correct types
    for col in ["open", "high", "low", "close", "volume"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df["time"] = pd.to_numeric(df["time"], errors="coerce").astype("int64")
    df["datetime"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.set_index("time").sort_index()
    return df


def save_candles(
    candles: List[Dict[str, Any]],
    symbol: str,
    resolution: str,
) -> Path:
    """
    Merge incoming candles with any existing Parquet file, deduplicating
    on the time index, and write back atomically.

    Returns:
        Path to the saved Parquet file.
    """
    path = _parquet_path(symbol, resolution)
    if not candles:
        return path

    new_df = candles_to_df(candles)

    if path.exists():
        existing = pd.read_parquet(path)
        combined = pd.concat([existing, new_df])
        combined = combined[~combined.index.duplicated(keep="last")]
        combined = combined.sort_index()
    else:
        combined = new_df

    tmp_path = path.with_suffix(".parquet.tmp")
    combined.to_parquet(tmp_path, engine="pyarrow", compression="snappy")
    os.replace(tmp_path, path)
    logger.info("Saved %d candles → %s", len(combined), path)
    return path


def save_enriched_candles(
    df_enriched: pd.DataFrame,
    symbol: str,
    resolution: str,
) -> Path:
    """
    Atomically persist merged OHLCV + CoinGlass/synthetic liquidation features to
    `data/parquet/{symbol}_{resolution}.parquet`, deduplicated by time index.
    """
    path = _enriched_parquet_path(symbol.upper(), resolution)
    if df_enriched is None or df_enriched.empty:
        return path

    work = df_enriched.copy()
    if "datetime" not in work.columns:
        work["datetime"] = pd.to_datetime(work.index, unit="s", utc=True)

    if path.exists():
        existing = pd.read_parquet(path)
        combined = pd.concat([existing, work])
        combined = combined[~combined.index.duplicated(keep="last")]
        combined = combined.sort_index()
    else:
        combined = work.sort_index()

    tmp_path = path.with_suffix(".parquet.tmp")
    combined.to_parquet(tmp_path, engine="pyarrow", compression="snappy")
    os.replace(tmp_path, path)
    logger.info("Saved %d enriched candles → %s", len(combined), path)
    return path


def load_candles(
    symbol: str,
    resolution: str,
    tail: Optional[int] = None,
    prefer_enriched: bool = False,
) -> pd.DataFrame:
    """
    Load stored candles from Parquet. When `prefer_enriched=True` and
    `data/parquet/{symbol}_{resolution}.parquet` exists cleanly with >= rows
    or up-to-date timestamps, load the enriched frame seamlessly.
    """
    sym = symbol.upper()
    path = _parquet_path(sym, resolution)
    enr_path = _enriched_parquet_path(sym, resolution)

    chosen = path
    if prefer_enriched and enr_path.exists():
        chosen = enr_path
    elif not path.exists() and enr_path.exists():
        chosen = enr_path

    if not chosen.exists():
        logger.warning("No Parquet file found at %s", chosen)
        return pd.DataFrame()

    df = pd.read_parquet(chosen)
    if tail:
        df = df.iloc[-tail:]
    return df


# ---------------------------------------------------------------------------
# SQLite helpers (async)
# ---------------------------------------------------------------------------

_NOTIFICATION_CHECKPOINTS_DDL = """
CREATE TABLE IF NOT EXISTS notification_checkpoints (
    symbol           TEXT NOT NULL,
    resolution       TEXT NOT NULL,
    strategy         TEXT NOT NULL,
    last_notified_ts INTEGER NOT NULL,
    PRIMARY KEY (symbol, resolution, strategy)
)
"""

_DECISION_MEMORY_DDL = """
CREATE TABLE IF NOT EXISTS decision_memory (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT NOT NULL,
    strategy    TEXT NOT NULL,
    session     TEXT NOT NULL,
    regime      TEXT NOT NULL,
    side        TEXT DEFAULT '',
    outcome     TEXT NOT NULL,
    r_multiple  REAL NOT NULL,
    net_pnl     REAL DEFAULT 0.0,
    lesson_text TEXT NOT NULL,
    source      TEXT DEFAULT 'paper',
    ts          INTEGER NOT NULL
)
"""

_STRATEGY_PROMOTIONS_DDL = """
CREATE TABLE IF NOT EXISTS strategy_promotions (
    symbol              TEXT NOT NULL,
    strategy_id         TEXT NOT NULL,
    promoted_to_live    INTEGER NOT NULL DEFAULT 0,
    in_sample_pf        REAL DEFAULT 0.0,
    oos_walk_forward_pf REAL DEFAULT 0.0,
    insample_mcpt_p     REAL DEFAULT 1.0,
    walk_forward_mcpt_p REAL DEFAULT 1.0,
    in_sample_trades    INTEGER DEFAULT 0,
    oos_trades          INTEGER DEFAULT 0,
    sl_diagnostics_json TEXT DEFAULT '{}',
    updated_at          INTEGER NOT NULL,
    PRIMARY KEY (symbol, strategy_id)
)
"""

_SHADOW_RESEARCH_DDL = """
CREATE TABLE IF NOT EXISTS shadow_research_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    side        TEXT NOT NULL,
    entry_price REAL,
    stop_loss   REAL,
    take_profit REAL,
    rr_ratio    REAL,
    trend_tier  TEXT DEFAULT '',
    reason      TEXT DEFAULT '',
    bar_ts      INTEGER NOT NULL,
    created_at  INTEGER NOT NULL
)
"""

_EVOLUTION_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS strategy_evolution_runs (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id                  TEXT DEFAULT '',
    symbol                  TEXT NOT NULL,
    strategy_id             TEXT NOT NULL,
    generation              INTEGER NOT NULL,
    iterations              INTEGER NOT NULL,
    status                  TEXT NOT NULL,
    best_params_json        TEXT NOT NULL,
    before_params_json      TEXT DEFAULT '{}',
    overall_pf              REAL DEFAULT 0.0,
    worst_regime_pf         REAL DEFAULT 0.0,
    regime_stats_json       TEXT DEFAULT '{}',
    sl_diagnosis_json       TEXT DEFAULT '{}',
    dominant_sl_cause       TEXT DEFAULT '',
    insample_mcpt_p         REAL DEFAULT 1.0,
    walk_forward_mcpt_p     REAL DEFAULT 1.0,
    oos_walk_forward_pf     REAL DEFAULT 0.0,
    promoted_to_live        INTEGER NOT NULL DEFAULT 0,
    verdict                 TEXT DEFAULT '',
    created_at              INTEGER NOT NULL
)
"""

_WORKSPACE_STATE_DDL = """
CREATE TABLE IF NOT EXISTS workspace_state (
    workspace_id TEXT PRIMARY KEY,
    state_json   TEXT NOT NULL,
    updated_at   INTEGER NOT NULL
)
"""

_AI_AGENT_UPGRADES_DDL = """
CREATE TABLE IF NOT EXISTS ai_agent_upgrades (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id           TEXT NOT NULL,
    symbol                TEXT NOT NULL DEFAULT 'ALL',
    version               INTEGER NOT NULL DEFAULT 1,
    before_params_json    TEXT NOT NULL DEFAULT '{}',
    upgraded_params_json  TEXT NOT NULL DEFAULT '{}',
    autopsy_summary_json  TEXT NOT NULL DEFAULT '{}',
    oos_before_json       TEXT NOT NULL DEFAULT '{}',
    oos_after_json        TEXT NOT NULL DEFAULT '{}',
    active                INTEGER NOT NULL DEFAULT 1,
    created_at            INTEGER NOT NULL
)
"""

_INDICATOR_PAPER_TRADES_DDL = """
CREATE TABLE IF NOT EXISTS indicator_paper_trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT NOT NULL,
    resolution      TEXT NOT NULL,
    indicator_id    TEXT NOT NULL,
    indicator_name  TEXT NOT NULL,
    side            TEXT NOT NULL,
    entry_price     REAL NOT NULL,
    stop_loss       REAL NOT NULL,
    take_profit     REAL NOT NULL,
    atr_at_entry    REAL NOT NULL,
    entry_ts        INTEGER NOT NULL,
    exit_ts         INTEGER,
    exit_price      REAL,
    exit_reason     TEXT DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'OPEN',
    outcome         TEXT NOT NULL DEFAULT 'OPEN',
    r_multiple      REAL NOT NULL DEFAULT 0.0,
    bars_held       INTEGER NOT NULL DEFAULT 0,
    params_json     TEXT NOT NULL DEFAULT '{}',
    detail          TEXT NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    UNIQUE(symbol, resolution, indicator_id, entry_ts)
)
"""

_INDICATOR_RANKINGS_DDL = """
CREATE TABLE IF NOT EXISTS indicator_rankings (
    symbol                    TEXT NOT NULL,
    resolution                TEXT NOT NULL,
    indicator_id              TEXT NOT NULL,
    indicator_name            TEXT NOT NULL,
    active_signal             TEXT NOT NULL DEFAULT 'WAIT',
    best_params_json          TEXT NOT NULL DEFAULT '{}',
    live_win_rate             REAL NOT NULL DEFAULT 0.0,
    historical_win_rate       REAL NOT NULL DEFAULT 0.0,
    historical_profit_factor  REAL NOT NULL DEFAULT 0.0,
    historical_trades         INTEGER NOT NULL DEFAULT 0,
    avg_r_multiple            REAL NOT NULL DEFAULT 0.0,
    live_wins                 INTEGER NOT NULL DEFAULT 0,
    live_losses               INTEGER NOT NULL DEFAULT 0,
    total_live_trades         INTEGER NOT NULL DEFAULT 0,
    trust_badge               TEXT NOT NULL DEFAULT 'Testing',
    conviction                INTEGER NOT NULL DEFAULT 0,
    detail                    TEXT NOT NULL DEFAULT '',
    updated_at                INTEGER NOT NULL,
    PRIMARY KEY (symbol, resolution, indicator_id)
)
"""

_STRATEGY_PAPER_TRADES_DDL = """
CREATE TABLE IF NOT EXISTS strategy_paper_trades (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol          TEXT NOT NULL,
    resolution      TEXT NOT NULL,
    strategy_id     TEXT NOT NULL,
    strategy_name   TEXT NOT NULL,
    side            TEXT NOT NULL,
    entry_price     REAL NOT NULL,
    stop_loss       REAL NOT NULL,
    take_profit     REAL NOT NULL,
    atr_at_entry    REAL NOT NULL,
    entry_ts        INTEGER NOT NULL,
    exit_ts         INTEGER,
    exit_price      REAL,
    exit_reason     TEXT DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'OPEN',
    outcome         TEXT NOT NULL DEFAULT 'OPEN',
    r_multiple      REAL NOT NULL DEFAULT 0.0,
    bars_held       INTEGER NOT NULL DEFAULT 0,
    conviction      INTEGER NOT NULL DEFAULT 0,
    detail          TEXT NOT NULL DEFAULT '',
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    UNIQUE(symbol, resolution, strategy_id, entry_ts)
)
"""


def _ensure_quant_tables_sync(db_file: Path) -> None:
    """Synchronously guarantee checkpoint, memory, promotion, shadow, evolution, workspace, AI upgrade & research lab tables exist."""
    db_file.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_file) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(_NOTIFICATION_CHECKPOINTS_DDL)
        conn.execute(_DECISION_MEMORY_DDL)
        conn.execute(_STRATEGY_PROMOTIONS_DDL)
        conn.execute(_SHADOW_RESEARCH_DDL)
        conn.execute(_EVOLUTION_RUNS_DDL)
        conn.execute(_WORKSPACE_STATE_DDL)
        conn.execute(_AI_AGENT_UPGRADES_DDL)
        conn.execute(_INDICATOR_PAPER_TRADES_DDL)
        conn.execute(_INDICATOR_RANKINGS_DDL)
        conn.execute(_STRATEGY_PAPER_TRADES_DDL)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_decision_memory_sym_strat_ts ON decision_memory(symbol, strategy, ts DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_shadow_research_sym_ts ON shadow_research_log(symbol, bar_ts DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_evo_runs_sym_strat_ts ON strategy_evolution_runs(symbol, strategy_id, created_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_upgrades_strat_ver ON ai_agent_upgrades(strategy_id, symbol, version DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ind_paper_sym_status ON indicator_paper_trades(symbol, resolution, status, indicator_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_strat_paper_sym_status ON strategy_paper_trades(symbol, resolution, status, strategy_id)"
        )
        conn.commit()


async def init_db(db_path: Optional[Path] = None) -> None:
    """Create SQLite schema if it doesn't exist."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    target_db.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(target_db) as db:
        await db.execute("PRAGMA journal_mode=WAL;")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS ticker_snapshots (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol      TEXT NOT NULL,
                mark_price  REAL,
                spot_price  REAL,
                volume      REAL,
                open_interest REAL,
                funding_rate  REAL,
                best_bid    REAL,
                best_ask    REAL,
                ts          INTEGER NOT NULL,
                raw_json    TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS system_events (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                level   TEXT,
                message TEXT,
                ts      INTEGER NOT NULL
            )
        """)
        await db.execute(_NOTIFICATION_CHECKPOINTS_DDL)
        await db.execute(_DECISION_MEMORY_DDL)
        await db.execute(_STRATEGY_PROMOTIONS_DDL)
        await db.execute(_SHADOW_RESEARCH_DDL)
        await db.execute(_EVOLUTION_RUNS_DDL)
        await db.execute(_WORKSPACE_STATE_DDL)
        await db.execute(_AI_AGENT_UPGRADES_DDL)
        await db.execute(_INDICATOR_PAPER_TRADES_DDL)
        await db.execute(_INDICATOR_RANKINGS_DDL)
        await db.execute(_STRATEGY_PAPER_TRADES_DDL)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_ticker_sym_ts ON ticker_snapshots(symbol, ts)")
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_decision_memory_sym_strat_ts ON decision_memory(symbol, strategy, ts DESC)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_shadow_research_sym_ts ON shadow_research_log(symbol, bar_ts DESC)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_evo_runs_sym_strat_ts ON strategy_evolution_runs(symbol, strategy_id, created_at DESC)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_ai_upgrades_strat_ver ON ai_agent_upgrades(strategy_id, symbol, version DESC)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_ind_paper_sym_status ON indicator_paper_trades(symbol, resolution, status, indicator_id)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_strat_paper_sym_status ON strategy_paper_trades(symbol, resolution, status, strategy_id)"
        )
        await db.commit()
    logger.info("SQLite DB initialised at %s", target_db)


async def save_ticker_snapshot(ticker: Dict[str, Any]) -> None:
    """Persist a live ticker snapshot to SQLite."""
    import json
    async with aiosqlite.connect(_SQLITE_DB) as db:
        await db.execute(
            """INSERT INTO ticker_snapshots
               (symbol, mark_price, spot_price, volume, open_interest,
                funding_rate, best_bid, best_ask, ts, raw_json)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                ticker.get("symbol"),
                ticker.get("mark_price"),
                ticker.get("spot_price"),
                ticker.get("volume"),
                ticker.get("open_interest"),
                ticker.get("funding_rate"),
                ticker.get("best_bid"),
                ticker.get("best_ask"),
                ticker.get("timestamp"),
                json.dumps(ticker.get("raw", {})),
            ),
        )
        await db.commit()


async def get_latest_ticker(symbol: str) -> Optional[Dict[str, Any]]:
    """Fetch the most recent persisted ticker for a symbol."""
    import json
    async with aiosqlite.connect(_SQLITE_DB) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """SELECT * FROM ticker_snapshots
               WHERE symbol=? ORDER BY ts DESC LIMIT 1""",
            (symbol,),
        ) as cursor:
            row = await cursor.fetchone()
            if row is None:
                return None
            return dict(row)


# ---------------------------------------------------------------------------
# Notification Checkpoint Helpers (Anti-Burst Deduplication)
# ---------------------------------------------------------------------------

async def get_notification_checkpoint(
    symbol: str,
    resolution: str,
    strategy: str,
    db_path: Optional[Path] = None,
) -> Optional[int]:
    """Return last notified closed candle timestamp for `(symbol, resolution, strategy)`."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    async with aiosqlite.connect(target_db) as db:
        async with db.execute(
            """SELECT last_notified_ts FROM notification_checkpoints
               WHERE symbol=? AND resolution=? AND strategy=?""",
            (symbol.upper(), resolution, strategy),
        ) as cur:
            row = await cur.fetchone()
            return int(row[0]) if row is not None else None


async def set_notification_checkpoint(
    symbol: str,
    resolution: str,
    strategy: str,
    ts: int,
    db_path: Optional[Path] = None,
    only_if_greater: bool = True,
) -> int:
    """Persist updated `last_notified_ts` in `notification_checkpoints`."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    sym = symbol.upper()
    ts_i = int(ts)
    async with aiosqlite.connect(target_db) as db:
        if only_if_greater:
            await db.execute(
                """INSERT INTO notification_checkpoints (symbol, resolution, strategy, last_notified_ts)
                   VALUES (?,?,?,?)
                   ON CONFLICT(symbol, resolution, strategy)
                   DO UPDATE SET last_notified_ts = MAX(last_notified_ts, excluded.last_notified_ts)""",
                (sym, resolution, strategy, ts_i),
            )
        else:
            await db.execute(
                """INSERT INTO notification_checkpoints (symbol, resolution, strategy, last_notified_ts)
                   VALUES (?,?,?,?)
                   ON CONFLICT(symbol, resolution, strategy)
                   DO UPDATE SET last_notified_ts = excluded.last_notified_ts""",
                (sym, resolution, strategy, ts_i),
            )
        await db.commit()
    return ts_i


async def seed_notification_checkpoints_from_parquet(
    symbols: Sequence[str],
    resolutions: Sequence[str],
    strategies: Sequence[str],
    drop_unclosed_fn: Optional[Callable[..., Any]] = None,
    res_seconds_map: Optional[Dict[str, int]] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, int]:
    """
    Seed `last_notified_ts` for every `(symbol, resolution, strategy)` to the latest
    closed Parquet candle timestamp on server startup so historical signals never re-fire.
    """
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    now_s = int(time.time())
    res_secs_lookup = res_seconds_map or {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}

    rows_to_upsert: List[tuple] = []
    seeded: Dict[str, int] = {}

    for sym_raw in symbols:
        sym = sym_raw.upper()
        for res in resolutions:
            res_secs = int(res_secs_lookup.get(res, 900))
            default_closed = ((now_s // res_secs) * res_secs) - res_secs
            latest_closed_ts = default_closed

            df = load_candles(sym, res)
            if not df.empty:
                if drop_unclosed_fn is not None:
                    df_closed, _ = drop_unclosed_fn(df, resolution=res)
                else:
                    df_closed = df
                if not df_closed.empty:
                    latest_closed_ts = max(default_closed, int(df_closed.index[-1]))

            seeded[f"{sym}:{res}"] = latest_closed_ts
            for strat in strategies:
                rows_to_upsert.append((sym, res, strat, latest_closed_ts))

    if rows_to_upsert:
        async with aiosqlite.connect(target_db) as db:
            await db.executemany(
                """INSERT INTO notification_checkpoints (symbol, resolution, strategy, last_notified_ts)
                   VALUES (?,?,?,?)
                   ON CONFLICT(symbol, resolution, strategy)
                   DO UPDATE SET last_notified_ts = MAX(last_notified_ts, excluded.last_notified_ts)""",
                rows_to_upsert,
            )
            await db.commit()

    return seeded


# ---------------------------------------------------------------------------
# Decision Memory (Settle-and-Reflect Post-Mortem Store)
# ---------------------------------------------------------------------------

def record_decision_memory_sync(
    symbol: str,
    strategy: str,
    session: str,
    regime: str,
    outcome: str,
    r_multiple: float,
    lesson_text: str,
    *,
    side: str = "",
    net_pnl: float = 0.0,
    source: str = "paper",
    ts: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Synchronously append (or update duplicate timestamp) in `decision_memory`."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    sym = symbol.upper()
    ts_val = int(ts if ts is not None else time.time())
    with sqlite3.connect(target_db) as conn:
        existing = conn.execute(
            """SELECT id FROM decision_memory
               WHERE symbol=? AND strategy=? AND source=? AND ts=? LIMIT 1""",
            (sym, strategy, source, ts_val),
        ).fetchone()
        if existing is not None:
            conn.execute(
                """UPDATE decision_memory
                   SET session=?, regime=?, side=?, outcome=?, r_multiple=?, net_pnl=?, lesson_text=?
                   WHERE id=?""",
                (session, regime, side, outcome, float(r_multiple), float(net_pnl), lesson_text, int(existing[0])),
            )
            conn.commit()
            return int(existing[0])

        cur = conn.execute(
            """INSERT INTO decision_memory
               (symbol, strategy, session, regime, side, outcome, r_multiple, net_pnl, lesson_text, source, ts)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                sym,
                strategy,
                session,
                regime,
                side,
                outcome,
                float(r_multiple),
                float(net_pnl),
                lesson_text,
                source,
                ts_val,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_recent_decision_memory_sync(
    symbol: str,
    strategy: Optional[str] = None,
    limit: int = 10,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Fetch the most recent post-mortem lessons for `(symbol, strategy)` synchronously."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    sym = symbol.upper()
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        if strategy and strategy not in ("all", "none"):
            rows = conn.execute(
                """SELECT * FROM decision_memory
                   WHERE symbol=? AND strategy=?
                   ORDER BY ts DESC, id DESC LIMIT ?""",
                (sym, strategy, int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM decision_memory
                   WHERE symbol=?
                   ORDER BY ts DESC, id DESC LIMIT ?""",
                (sym, int(limit)),
            ).fetchall()
    return [dict(r) for r in rows]


async def record_decision_memory(
    symbol: str,
    strategy: str,
    session: str,
    regime: str,
    outcome: str,
    r_multiple: float,
    lesson_text: str,
    *,
    side: str = "",
    net_pnl: float = 0.0,
    source: str = "paper",
    ts: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Async wrapper over `record_decision_memory_sync`."""
    return await asyncio.to_thread(
        record_decision_memory_sync,
        symbol,
        strategy,
        session,
        regime,
        outcome,
        r_multiple,
        lesson_text,
        side=side,
        net_pnl=net_pnl,
        source=source,
        ts=ts,
        db_path=db_path,
    )


async def get_recent_decision_memory(
    symbol: str,
    strategy: Optional[str] = None,
    limit: int = 10,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Async wrapper over `get_recent_decision_memory_sync`."""
    return await asyncio.to_thread(
        get_recent_decision_memory_sync,
        symbol,
        strategy=strategy,
        limit=limit,
        db_path=db_path,
    )


# ---------------------------------------------------------------------------
# Strategy Promotion Gate & Shadow Research Persistence
# ---------------------------------------------------------------------------

def upsert_strategy_promotion_sync(
    *,
    symbol: str,
    strategy_id: str,
    promoted_to_live: bool,
    in_sample_pf: float,
    oos_walk_forward_pf: float,
    insample_mcpt_p: float,
    walk_forward_mcpt_p: float,
    in_sample_trades: int = 0,
    oos_trades: int = 0,
    sl_diagnostics_json: str = "{}",
    updated_at: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> None:
    """Persist statistical promotion gate status for `(symbol, strategy_id)`."""
    import time as _time
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    ts_val = int(updated_at if updated_at is not None else _time.time())
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            """INSERT INTO strategy_promotions (
                   symbol, strategy_id, promoted_to_live, in_sample_pf,
                   oos_walk_forward_pf, insample_mcpt_p, walk_forward_mcpt_p,
                   in_sample_trades, oos_trades, sl_diagnostics_json, updated_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(symbol, strategy_id) DO UPDATE SET
                   promoted_to_live=excluded.promoted_to_live,
                   in_sample_pf=excluded.in_sample_pf,
                   oos_walk_forward_pf=excluded.oos_walk_forward_pf,
                   insample_mcpt_p=excluded.insample_mcpt_p,
                   walk_forward_mcpt_p=excluded.walk_forward_mcpt_p,
                   in_sample_trades=excluded.in_sample_trades,
                   oos_trades=excluded.oos_trades,
                   sl_diagnostics_json=excluded.sl_diagnostics_json,
                   updated_at=excluded.updated_at""",
            (
                symbol.upper(),
                str(strategy_id),
                1 if promoted_to_live else 0,
                float(in_sample_pf),
                float(oos_walk_forward_pf),
                float(insample_mcpt_p),
                float(walk_forward_mcpt_p),
                int(in_sample_trades),
                int(oos_trades),
                str(sl_diagnostics_json or "{}"),
                ts_val,
            ),
        )
        conn.commit()


def get_strategy_promotions_sync(
    symbol: Optional[str] = None,
    strategy_id: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Fetch strategy promotion statuses sorted by promotion state and OOS PF."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    clauses: List[str] = []
    params: List[Any] = []
    if symbol:
        clauses.append("symbol=?")
        params.append(symbol.upper())
    if strategy_id:
        clauses.append("strategy_id=?")
        params.append(str(strategy_id))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""SELECT * FROM strategy_promotions {where}
                ORDER BY promoted_to_live DESC, oos_walk_forward_pf DESC""",
            tuple(params),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["promoted_to_live"] = bool(item.get("promoted_to_live", 0))
        try:
            item["sl_diagnostics"] = json.loads(item.get("sl_diagnostics_json") or "{}")
        except Exception:
            item["sl_diagnostics"] = {}
        out.append(item)
    return out


def is_strategy_promoted_sync(
    symbol: str,
    strategy_id: str,
    db_path: Optional[Path] = None,
) -> bool:
    """Strict promotion gate lookup: returns True ONLY if explicitly promoted in SQLite."""
    rows = get_strategy_promotions_sync(symbol=symbol, strategy_id=strategy_id, db_path=db_path)
    return bool(rows and rows[0].get("promoted_to_live") is True)


def record_shadow_research_sync(
    *,
    symbol: str,
    strategy_id: str,
    side: str,
    entry_price: float,
    stop_loss: float,
    take_profit: float,
    rr_ratio: float,
    trend_tier: str,
    reason: str,
    bar_ts: int,
    db_path: Optional[Path] = None,
) -> int:
    """Log unpromoted strategy hits as SHADOW_RESEARCH without sending live alerts."""
    import time as _time
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    now_ts = int(_time.time())
    with sqlite3.connect(target_db) as conn:
        existing = conn.execute(
            """SELECT id FROM shadow_research_log
               WHERE symbol=? AND strategy_id=? AND side=? AND bar_ts=? LIMIT 1""",
            (symbol.upper(), str(strategy_id), side, int(bar_ts)),
        ).fetchone()
        if existing is not None:
            return int(existing[0])
        cur = conn.execute(
            """INSERT INTO shadow_research_log (
                   symbol, strategy_id, side, entry_price, stop_loss, take_profit,
                   rr_ratio, trend_tier, reason, bar_ts, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                symbol.upper(),
                str(strategy_id),
                side,
                float(entry_price),
                float(stop_loss),
                float(take_profit),
                float(rr_ratio),
                str(trend_tier),
                str(reason),
                int(bar_ts),
                now_ts,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_shadow_research_sync(
    symbol: Optional[str] = None,
    limit: int = 30,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        if symbol:
            rows = conn.execute(
                "SELECT * FROM shadow_research_log WHERE symbol=? ORDER BY bar_ts DESC, id DESC LIMIT ?",
                (symbol.upper(), int(limit)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM shadow_research_log ORDER BY bar_ts DESC, id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    return [dict(r) for r in rows]


async def get_strategy_promotions(
    symbol: Optional[str] = None,
    strategy_id: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    return await asyncio.to_thread(
        get_strategy_promotions_sync, symbol=symbol, strategy_id=strategy_id, db_path=db_path
    )


async def record_shadow_research(**kwargs: Any) -> int:
    return await asyncio.to_thread(record_shadow_research_sync, **kwargs)


def record_evolution_run_sync(
    *,
    job_id: str,
    symbol: str,
    strategy_id: str,
    generation: int,
    iterations: int,
    status: str,
    best_params: Dict[str, Any],
    before_params: Optional[Dict[str, Any]] = None,
    overall_pf: float = 0.0,
    worst_regime_pf: float = 0.0,
    regime_stats: Optional[Dict[str, Any]] = None,
    sl_diagnosis: Optional[Dict[str, Any]] = None,
    dominant_sl_cause: str = "",
    insample_mcpt_p: float = 1.0,
    walk_forward_mcpt_p: float = 1.0,
    oos_walk_forward_pf: float = 0.0,
    promoted_to_live: bool = False,
    verdict: str = "",
    db_path: Optional[Path] = None,
) -> int:
    """Persist AI strategy evolution lineage & SL diagnosis results in SQLite."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    now_ts = int(time.time())
    with sqlite3.connect(target_db) as conn:
        cur = conn.execute(
            """INSERT INTO strategy_evolution_runs (
                   job_id, symbol, strategy_id, generation, iterations, status,
                   best_params_json, before_params_json, overall_pf, worst_regime_pf,
                   regime_stats_json, sl_diagnosis_json, dominant_sl_cause,
                   insample_mcpt_p, walk_forward_mcpt_p, oos_walk_forward_pf,
                   promoted_to_live, verdict, created_at
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                str(job_id or ""),
                symbol.upper(),
                str(strategy_id),
                int(generation),
                int(iterations),
                str(status),
                json.dumps(best_params or {}),
                json.dumps(before_params or {}),
                float(overall_pf),
                float(worst_regime_pf),
                json.dumps(regime_stats or {}),
                json.dumps(sl_diagnosis or {}),
                str(dominant_sl_cause or ""),
                float(insample_mcpt_p),
                float(walk_forward_mcpt_p),
                float(oos_walk_forward_pf),
                1 if promoted_to_live else 0,
                str(verdict or ""),
                now_ts,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_evolution_runs_sync(
    symbol: Optional[str] = None,
    strategy_id: Optional[str] = None,
    limit: int = 50,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Fetch recent evolution runs with deserialized params, regimes & SL diagnostics."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    clauses: List[str] = []
    params: List[Any] = []
    if symbol:
        clauses.append("symbol=?")
        params.append(symbol.upper())
    if strategy_id:
        clauses.append("strategy_id=?")
        params.append(str(strategy_id))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(int(limit))
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""SELECT * FROM strategy_evolution_runs {where}
                ORDER BY created_at DESC, id DESC LIMIT ?""",
            tuple(params),
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["promoted_to_live"] = bool(item.get("promoted_to_live", 0))
        for json_col, out_col in (
            ("best_params_json", "best_params"),
            ("before_params_json", "before_params"),
            ("regime_stats_json", "regime_stats"),
            ("sl_diagnosis_json", "sl_diagnosis"),
        ):
            try:
                item[out_col] = json.loads(item.get(json_col) or "{}")
            except Exception:
                item[out_col] = {}
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Workspace & AI Agent Upgrade Persistence
# ---------------------------------------------------------------------------

def save_workspace_state_sync(
    state: Dict[str, Any],
    workspace_id: str = "default",
    updated_at: Optional[int] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Persist serialized frontend chart & panel layout state to SQLite."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    wid = str(workspace_id or "default")
    ts_val = int(updated_at) if updated_at is not None else int(time.time())
    clean_state = dict(state or {})
    if clean_state.get("activeTab") == "paper":
        clean_state["activeTab"] = "workbench"
    payload_str = json.dumps(clean_state, allow_nan=False)
    with sqlite3.connect(target_db) as conn:
        conn.execute(
            """INSERT INTO workspace_state (workspace_id, state_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(workspace_id) DO UPDATE SET
                 state_json = excluded.state_json,
                 updated_at = excluded.updated_at""",
            (wid, payload_str, ts_val),
        )
        conn.commit()
    return {"workspace_id": wid, "updated_at": ts_val, "state": clean_state}


def get_workspace_state_sync(
    workspace_id: str = "default",
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Load persisted frontend workspace state from SQLite."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    wid = str(workspace_id or "default")
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT workspace_id, state_json, updated_at FROM workspace_state WHERE workspace_id=?",
            (wid,),
        ).fetchone()
    if row is None:
        return {"workspace_id": wid, "found": False, "updated_at": 0, "state": None}
    try:
        parsed = json.loads(row["state_json"] or "{}")
    except Exception:
        parsed = {}
    if isinstance(parsed, dict) and parsed.get("activeTab") == "paper":
        parsed["activeTab"] = "workbench"
    return {
        "workspace_id": str(row["workspace_id"]),
        "found": True,
        "updated_at": int(row["updated_at"] or 0),
        "state": parsed,
    }


def _decode_agent_upgrade_row(row: sqlite3.Row) -> Dict[str, Any]:
    item = dict(row)
    item["active"] = bool(item.get("active", 0))
    for src, dst in (
        ("before_params_json", "before_params"),
        ("upgraded_params_json", "upgraded_params"),
        ("autopsy_summary_json", "autopsy_summary"),
        ("oos_before_json", "oos_before"),
        ("oos_after_json", "oos_after"),
    ):
        try:
            item[dst] = json.loads(item.get(src) or "{}")
        except Exception:
            item[dst] = {}
        item.pop(src, None)
    return item


def save_agent_upgrade_sync(
    *,
    strategy_id: str,
    symbol: str = "ALL",
    before_params: Dict[str, Any],
    upgraded_params: Dict[str, Any],
    autopsy_summary: Dict[str, Any],
    oos_before: Dict[str, Any],
    oos_after: Dict[str, Any],
    db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Persist an incremented version (v1 -> v2 -> v3) of tuned agent parameters to SQLite."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    sym = str(symbol or "ALL").upper()
    strat = str(strategy_id)
    now_ts = int(time.time())
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        cur_max = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS max_v FROM ai_agent_upgrades WHERE strategy_id=? AND symbol=?",
            (strat, sym),
        ).fetchone()
        next_ver = int(cur_max["max_v"] if cur_max else 0) + 1
        conn.execute(
            "UPDATE ai_agent_upgrades SET active=0 WHERE strategy_id=? AND symbol=?",
            (strat, sym),
        )
        cur = conn.execute(
            """INSERT INTO ai_agent_upgrades
               (strategy_id, symbol, version, before_params_json, upgraded_params_json,
                autopsy_summary_json, oos_before_json, oos_after_json, active, created_at)
               VALUES (?,?,?,?,?,?,?,?,1,?)""",
            (
                strat,
                sym,
                next_ver,
                json.dumps(before_params or {}, allow_nan=False),
                json.dumps(upgraded_params or {}, allow_nan=False),
                json.dumps(autopsy_summary or {}, allow_nan=False),
                json.dumps(oos_before or {}, allow_nan=False),
                json.dumps(oos_after or {}, allow_nan=False),
                now_ts,
            ),
        )
        new_id = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM ai_agent_upgrades WHERE id=?", (new_id,)).fetchone()
    return _decode_agent_upgrade_row(row) if row is not None else {"strategy_id": strat, "symbol": sym, "version": next_ver}


def get_latest_agent_upgrade_sync(
    strategy_id: str,
    symbol: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Fetch the latest active AI agent parameter upgrade for a strategy."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    strat = str(strategy_id)
    sym = str(symbol).upper() if symbol else None
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        if sym:
            row = conn.execute(
                """SELECT * FROM ai_agent_upgrades
                   WHERE strategy_id=? AND symbol IN (?, 'ALL')
                   ORDER BY CASE WHEN symbol=? THEN 0 ELSE 1 END, version DESC, id DESC LIMIT 1""",
                (strat, sym, sym),
            ).fetchone()
        else:
            row = conn.execute(
                """SELECT * FROM ai_agent_upgrades
                   WHERE strategy_id=?
                   ORDER BY version DESC, id DESC LIMIT 1""",
                (strat,),
            ).fetchone()
    return _decode_agent_upgrade_row(row) if row is not None else None


def get_all_active_agent_upgrades_sync(
    symbol: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return latest upgrade record keyed by strategy_id."""
    target_db = Path(db_path) if db_path is not None else _SQLITE_DB
    _ensure_quant_tables_sync(target_db)
    with sqlite3.connect(target_db) as conn:
        conn.row_factory = sqlite3.Row
        if symbol:
            sym = str(symbol).upper()
            rows = conn.execute(
                """SELECT * FROM ai_agent_upgrades
                   WHERE active=1 AND symbol IN (?, 'ALL')
                   ORDER BY CASE WHEN symbol=? THEN 0 ELSE 1 END, version DESC, id DESC""",
                (sym, sym),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM ai_agent_upgrades WHERE active=1 ORDER BY version DESC, id DESC"
            ).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        dec = _decode_agent_upgrade_row(r)
        sid = str(dec["strategy_id"])
        if sid not in out:
            out[sid] = dec
    return out
