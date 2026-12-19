# Quant Hydra — Agent Handoff Document

**Generated:** 2026-11-30T19:32:00+05:30  
**Workspace Root:** `C:\Users\itzma\Downloads\Quant-Hydra`  
**VCS Status:** Not a Git repository (`.git` does not exist; changes reside directly on disk).

---

## 1. Project Overview

**Quant Hydra** is a modular quantitative crypto futures research, charting, backtesting, and **100% virtual/paper** execution terminal modeled around **Delta Exchange India** perpetual contracts (`ETHUSD`, `BTCUSD`, `XAUTUSD`, `SOLUSD`, `XRPUSD` across `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `4h`, `1d`).

### Tech Stack
- **Backend:** Python 3.12, FastAPI, Uvicorn, `httpx`, `websockets`, `pandas`, `pyarrow` / `fastparquet`, `aiosqlite`, `scipy`, `Pillow`, `pytest` / `pytest-asyncio` (pinned in `requirements.txt`).
- **Frontend:** Next.js `14.2.3` (App Router), React `18.3.1`, TypeScript `5.5.2`, Tailwind CSS `3.4.4`, TradingView `lightweight-charts` `4.1.3`, `lucide-react` `1.84.0` (defined in `frontend/package.json`).
- **Storage:** Local Apache Parquet OHLCV files (`data/*.parquet`) + SQLite database (`data/quant_hydra.db`).
- **Config:** `config/settings.yaml`, `.env`, `pytest.ini`.

---

## 2. Current Task

Completed the **Human-Friendly UX, Simple vs. Pro Quant Mode, Interactive Architecture & Strategy Guide, and Auto-Rebuild Launcher** upgrade:
1. **Simple Mode vs. Pro Quant Mode Toggle (`Dashboard.tsx`, `QuantumConsensusPanel.tsx`, `BacktestLab.tsx`):**
   - Added a persisted `Simple` / `Pro` segmented toggle in the top header (`localStorage` `'qh_view_mode'`, defaulting to `'simple'`).
   - In **Simple Mode**, the ticker strip, Feature & Signal Lab cards, Quantum Consensus cards (Kronos, MiroFish Swarm, TradingAgents Committee), and Backtest summary highlight 1-sentence plain-English takeaways, while dense Z-scores, cohort flows, Bull/Bear debate arguments, and Walk-Forward/Monte Carlo/Pruning tables are tucked behind `"Show Technical Details"`. `Backtest & Quant Lab` surfaces essential controls (`Strategy`, `Currency`, `Initial Capital`, `Risk %`, `Run Backtest`) and tucks matrix/leverage/sizing/ATR/ADX tuning inside `"Advanced Parameters"`.
   - In **Pro Mode**, all telemetry, 4-pillar details, Walk-Forward splits, Monte Carlo distributions, and Pruning Matrices appear immediately.
2. **Built-In Interactive "How It Works" System Guide (`SystemGuideModal.tsx`, `Dashboard.tsx`):**
   - Added a `How It Works` button in the header opening an interactive modal with a clickable 5-stage pipeline diagram (`Data Vault -> Feature Engine -> Strategy Rules -> 4-Pillar Consensus & Risk -> Backtest & Virtual Desk`) showing exact repo file paths, plain-English explanations, and live status counts (`candleCount`, `regime`, `signalCount`, `consensusVerdict`, `openPositionsCount`), plus plain-English Strategy Cheat Sheets (`RP & ORB Sweep`, `Brad Goh Market Structure`, `Tori Fan Trendlines`, `Wyckoff Market Cycle`).
3. **Auto-Rebuild Frontend on Source Changes (`start_quant_hydra.ps1`) & Watcher Optimization (`core/storage.py`, `api/main.py`):**
   - Updated `start_quant_hydra.ps1` to compare `frontend/src/**` (and `package.json` / `next.config.js`) `LastWriteTime` against `frontend/.next/BUILD_ID` and automatically run `npm run build` whenever source files are newer or `BUILD_ID` is missing.
   - Added atomic `.tmp` + `os.replace` writes in `save_candles()` (`core/storage.py`) and gated `_live_signal_watcher_once()` per closed bar (`_watcher_evaluated_bar`) to avoid redundant 15-second Parquet/CPU re-evaluation between bar closes.

---

## 3. Verification Completed After Final Edits

- `cd frontend && npx tsc --noEmit`: **exited 0**.
- `cd frontend && npm run build`: **exited 0** (`/` and `/manual-backtest` compiled cleanly).
- `python -m pytest tests/ -v --tb=short`: **38 passed** in `19.56s`.
- `powershell -ExecutionPolicy Bypass -File .\start_quant_hydra.ps1 -NoBrowser` + live HTTP check: exited **0** with `health: 200`, `market: 200`, `consensus: 200`, `frontend: 200`, `manual-backtest: 200`, `10` static chunks `200 OK` (`0` bad assets).

---

## 4. Operational Notes

- Persistent production daemons (`uvicorn` on `:8000` and `next start` on `:3000`) are running and ready at `http://localhost:3000`.
- Paper-only execution remains enforced via `execution/paper_broker.py`.
