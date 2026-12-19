"""
Quant Hydra — backtest/job_manager.py
=====================================
Phase 3: Non-blocking Background Job Manager for Multi-Hundred / Multi-Thousand
Iteration Strategy Evolution & Validation Sweeps.

Guarantees:
    • `POST /api/backtest/evolution-sweep` returns `{"job_id": ..., "status": "RUNNING"}`
      in < 20ms without blocking FastAPI's event loop or timing out proxies.
    • Tracks live progress in memory + SQLite (`sweep_jobs` table).
    • Supports clean cancellation via `POST /api/backtest/jobs/{job_id}/cancel`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from backtest.evolution_agents import EVOLUTION_STRATEGY_IDS, run_evolution_sweep
from backtest.quant_math import sanitize_for_json
from core.config import cfg
from core.data_collector import sync_multi_asset_history
from core.storage import _ensure_quant_tables_sync

logger = logging.getLogger(__name__)

_SWEEP_JOBS_DDL = """
CREATE TABLE IF NOT EXISTS sweep_jobs (
    job_id               TEXT PRIMARY KEY,
    status               TEXT NOT NULL,
    job_type             TEXT NOT NULL,
    params_json          TEXT NOT NULL,
    completed_iterations INTEGER DEFAULT 0,
    total_iterations     INTEGER DEFAULT 0,
    current_strategy     TEXT DEFAULT '',
    current_symbol       TEXT DEFAULT '',
    best_pf_so_far       REAL DEFAULT 0.0,
    sl_diagnosis_json    TEXT DEFAULT '{}',
    result_json          TEXT DEFAULT '{}',
    error                TEXT DEFAULT '',
    created_at           INTEGER NOT NULL,
    updated_at           INTEGER NOT NULL
)
"""


class SweepJobManager:
    """Thread-safe in-memory + SQLite-backed background sweep job coordinator."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else Path(cfg["data"]["sqlite_db"])
        self._lock = threading.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._cancel_flags: Dict[str, threading.Event] = {}
        self._init_table()

    def _init_table(self) -> None:
        _ensure_quant_tables_sync(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(_SWEEP_JOBS_DDL)
            conn.commit()

    def _persist_job(self, job: Dict[str, Any]) -> None:
        clean = sanitize_for_json(job)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO sweep_jobs (
                       job_id, status, job_type, params_json,
                       completed_iterations, total_iterations,
                       current_strategy, current_symbol, best_pf_so_far,
                       sl_diagnosis_json, result_json, error,
                       created_at, updated_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(job_id) DO UPDATE SET
                       status=excluded.status,
                       completed_iterations=excluded.completed_iterations,
                       total_iterations=excluded.total_iterations,
                       current_strategy=excluded.current_strategy,
                       current_symbol=excluded.current_symbol,
                       best_pf_so_far=excluded.best_pf_so_far,
                       sl_diagnosis_json=excluded.sl_diagnosis_json,
                       result_json=excluded.result_json,
                       error=excluded.error,
                       updated_at=excluded.updated_at""",
                (
                    clean["job_id"],
                    clean["status"],
                    clean["job_type"],
                    json.dumps(clean.get("params") or {}, allow_nan=False),
                    int(clean.get("completed_iterations", 0)),
                    int(clean.get("total_iterations", 0)),
                    str(clean.get("current_strategy") or ""),
                    str(clean.get("current_symbol") or ""),
                    float(clean.get("best_pf_so_far", 0.0)),
                    json.dumps(clean.get("sl_diagnosis_summary") or {}, allow_nan=False),
                    json.dumps(clean.get("result") or {}, allow_nan=False),
                    str(clean.get("error") or ""),
                    int(clean.get("created_at", 0)),
                    int(clean.get("updated_at", 0)),
                ),
            )
            conn.commit()

    def start_evolution_job(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Register job immediately (< 20ms) and execute sweep in a background thread."""
        job_id = uuid.uuid4().hex[:12]
        now_ts = int(time.time())
        syms = [str(s).upper() for s in (params.get("symbols") or ["ETHUSD", "BTCUSD", "XAUTUSD", "SOLUSD", "ZECUSD", "XRPUSD"])]
        strats = list(params.get("strategy_ids") or EVOLUTION_STRATEGY_IDS)
        iters_per_pair = max(12, int(params.get("iterations_per_pair", 250)))
        total_iters = len(syms) * len(strats) * iters_per_pair

        job_state: Dict[str, Any] = {
            "job_id": job_id,
            "status": "RUNNING",
            "job_type": "evolution_sweep",
            "params": {**params, "symbols": syms, "strategy_ids": strats, "iterations_per_pair": iters_per_pair},
            "completed_iterations": 0,
            "total_iterations": total_iters,
            "current_strategy": strats[0] if strats else "",
            "current_symbol": syms[0] if syms else "",
            "best_pf_so_far": 0.0,
            "sl_diagnosis_summary": {},
            "result": None,
            "error": "",
            "created_at": now_ts,
            "updated_at": now_ts,
        }
        cancel_evt = threading.Event()
        with self._lock:
            self._jobs[job_id] = job_state
            self._cancel_flags[job_id] = cancel_evt
        self._persist_job(job_state)

        def _worker() -> None:
            try:
                if params.get("sync_before_sweep", False):
                    try:
                        asyncio.run(
                            asyncio.wait_for(
                                sync_multi_asset_history(
                                    days=int(params.get("days", 60)),
                                    symbols=syms,
                                    resolutions=["15m", "1h", "1d"],
                                ),
                                timeout=30.0,
                            )
                        )
                    except Exception as sync_exc:
                        logger.warning("Evolution pre-sync partial (%s): %s", job_id, sync_exc)

                last_persist = [time.monotonic()]

                def _on_progress(prog: Dict[str, Any]) -> None:
                    now_s = int(time.time())
                    with self._lock:
                        cur = self._jobs.get(job_id)
                        if cur is None:
                            return
                        cur["completed_iterations"] = int(prog.get("completed_iterations", cur["completed_iterations"]))
                        cur["total_iterations"] = int(prog.get("total_iterations", cur["total_iterations"]))
                        cur["current_strategy"] = str(prog.get("current_strategy", cur["current_strategy"]))
                        cur["current_symbol"] = str(prog.get("current_symbol", cur["current_symbol"]))
                        cur["best_pf_so_far"] = float(prog.get("best_pf_so_far", cur["best_pf_so_far"]))
                        cur["sl_diagnosis_summary"] = prog.get("sl_diagnosis_summary") or cur["sl_diagnosis_summary"]
                        cur["updated_at"] = now_s
                        snapshot = dict(cur)
                    if time.monotonic() - last_persist[0] >= 1.0:
                        last_persist[0] = time.monotonic()
                        self._persist_job(snapshot)

                sweep_out = run_evolution_sweep(
                    symbols=syms,
                    strategy_ids=strats,
                    resolution=str(params.get("resolution", "15m")),
                    iterations_per_pair=iters_per_pair,
                    n_mcpt_perms=max(12, int(params.get("n_mcpt_perms", 50))),
                    job_id=job_id,
                    persist=bool(params.get("persist", True)),
                    progress_cb=_on_progress,
                    cancel_check=cancel_evt.is_set,
                    db_path=self.db_path,
                )

                clean_out = sanitize_for_json(sweep_out)
                final_status = "CANCELLED" if cancel_evt.is_set() else "COMPLETED"
                with self._lock:
                    cur = self._jobs[job_id]
                    cur["status"] = final_status
                    cur["completed_iterations"] = int(clean_out.get("total_iterations", cur["completed_iterations"]))
                    cur["sl_diagnosis_summary"] = clean_out.get("sl_diagnosis_summary") or cur["sl_diagnosis_summary"]
                    cur["result"] = clean_out
                    cur["updated_at"] = int(time.time())
                    snapshot = dict(cur)
                self._persist_job(snapshot)
            except Exception as exc:
                logger.exception("Evolution job %s failed: %s", job_id, exc)
                with self._lock:
                    cur = self._jobs[job_id]
                    cur["status"] = "FAILED"
                    cur["error"] = str(exc)
                    cur["updated_at"] = int(time.time())
                    snapshot = dict(cur)
                self._persist_job(snapshot)

        t = threading.Thread(target=_worker, name=f"qh-evo-{job_id}", daemon=True)
        t.start()
        return {"job_id": job_id, "status": "RUNNING", "total_iterations": total_iters}

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            if job_id in self._jobs:
                return sanitize_for_json(dict(self._jobs[job_id]))
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM sweep_jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        for jcol, ocol in (("params_json", "params"), ("sl_diagnosis_json", "sl_diagnosis_summary"), ("result_json", "result")):
            try:
                parsed = json.loads(d.pop(jcol) or "{}")
                d[ocol] = parsed if (parsed or ocol != "result") else None
            except Exception:
                d[ocol] = None if ocol == "result" else {}
        return sanitize_for_json(d)

    def cancel_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            evt = self._cancel_flags.get(job_id)
            if evt is not None:
                evt.set()
            cur = self._jobs.get(job_id)
            if cur is not None and cur["status"] == "RUNNING":
                cur["status"] = "CANCELLED"
                cur["updated_at"] = int(time.time())
                snap = dict(cur)
                self._persist_job(snap)
                return sanitize_for_json(snap)
        return self.get_job(job_id)
