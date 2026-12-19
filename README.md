<div align="center">
  <img src="frontend/public/favicon.svg" alt="Quant Hydra Logo" width="72" height="72" />
  <h1>Quant Hydra</h1>
  <p><strong>Open-Source Institutional Crypto Futures Research, Real-Time SMC Charting &amp; Paper-Trading Terminal</strong></p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License: MIT" /></a>
    <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+" />
    <img src="https://img.shields.io/badge/FastAPI-0.111%2B-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/Next.js-14.2-000000?logo=nextdotjs&logoColor=white" alt="Next.js 14.2" />
    <a href="https://github.com/Manish3697/quant-hydra/actions/workflows/ci.yml"><img src="https://github.com/Manish3697/quant-hydra/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  </p>
</div>

---

## Demo & Screenshots

> Add your recordings and screenshots under [`docs/assets/`](docs/assets/) (`demo.gif`, `chart-workbench.png`, `research-lab.png`, `ai-strategy-lab.png`).

| Live Chart Workbench | Indicator & Strategy Research Lab |
| :---: | :---: |
| ![Quant Hydra Chart Workbench](docs/assets/chart-workbench.png) | ![Quant Hydra Research Lab](docs/assets/research-lab.png) |

| AI Strategy Lab & MCPT Validator | End-to-End Walkthrough |
| :---: | :---: |
| ![Quant Hydra AI Strategy Lab](docs/assets/ai-strategy-lab.png) | ![Quant Hydra Demo](docs/assets/demo.gif) |

---

## Why Quant Hydra?

Most open-source trading tools either stop at static Jupyter notebooks or render cluttered charts overloaded with overlapping indicators and repainting signals. **Quant Hydra** unifies a low-latency **FastAPI + WebSocket** quant engine with a **TradingView Lightweight Charts** workbench—combining causal market-structure analytics, automated paper-trade benchmarking, and Monte Carlo overfitting checks in one local-first workspace.

---

## Key Features

- **Real-Time WebSocket Candle Engine & Auto-Backfill**
  - Direct upstream Delta Exchange India WebSocket streaming (`wss://socket.india.delta.exchange`) relayed over `/ws/live/{symbol}/{resolution}` with `requestAnimationFrame` intra-bar candle updates.
  - `15s` bidirectional ping/pong heartbeats, `5s` data/pong watchdog, sub-second exponential reconnect backoff (`300ms` → `800ms` → `1.5s` → `3s`), and an automatic **1-second REST ticker bridge** so candles never freeze during network blips.
  - Strict Unix-second floor bucketing with automatic historical gap recovery on reconnect and tab wake.
- **CoinGlass-Style Multi-Workspace Tabs & Clutter-Free Overlays**
  - Isolated workspace tabs (`Workspace 1`, `Workspace 2`, `+` custom tabs) plus a top-bar **Hide All (`Alt+H`)** pure-price-action toggle.
  - Fixed 2-shelf non-overlapping pill engine (`Inner` & `Outer` shelves), HTML5 Retina canvas zones (3-Rule Order Blocks, FVGs, `50% EQ`, `LuxAlgo` Trendlines, `RP` / `CRT` / `QHS` / `Whale Psychology`), hover tooltips, and strict Bar Replay slicing.
- **Indicator & Strategy Research Lab**
  - Evaluates 7 non-repainting indicators (`LuxAlgo Trendlines with Breaks`, `SuperTrend`, `EMA 9/21`, `RSI Divergence`, `MACD`, `VWAP`, `Bollinger Squeeze`) and 11 strategies concurrently with live paper-trade Win Rate, Profit Factor, and trust badges persisted in SQLite.
  - **3-Mode Confluence Radar** (`Indicators` | `Strategies` | `Combined`) with win-rate-weighted consensus scoring (`-100` to `+100`).
- **AI Strategy Lab & MCPT Overfitting Guard**
  - Non-blocking background multi-regime diagnostics across `11` autonomous strategy agents with live per-agent progress streaming and 15-minute SQLite result caching.
  - Causal `neurotrader`-style In-Sample (`200` permutations) and Walk-Forward (`100` permutations) **Monte Carlo Permutation Tests (MCPT)** plus parameter stability plateau heatmaps.

---

## Architecture Overview

| Layer | Technology & Key Modules | Responsibility |
| :--- | :--- | :--- |
| **Frontend** | Next.js `14.2`, React `18`, TypeScript, Tailwind CSS, TradingView `lightweight-charts` `4.1` ([frontend/](frontend/)) | Interactive multi-workspace charting, 2-shelf HTML5 canvas overlays, Research Lab, Backtest Lab, and AI Strategy Lab |
| **Backend** | Python `3.12+`, FastAPI, Uvicorn, NumPy, Pandas, SciPy ([api/main.py](api/main.py), [backend/](backend/), [core/](core/), [backtest/](backtest/)) | Causal strategy & indicator engines, event-driven backtester, MCPT validator, Confluence Radar, and async background workers |
| **Storage** | Apache Parquet (`data/*.parquet`) & SQLite / `aiosqlite` (`data/quant_hydra.db`) ([core/storage.py](core/storage.py)) | Cache-first OHLCV persistence, workspace preferences, paper-trade telemetry, alerts, and 15-min diagnostic caches |
| **Live Feed** | Delta Exchange India WS (`v2/ticker`, `all_trades`, `ob_l1`, `candlestick_*`) + 1s REST fallback ([core/data_collector.py](core/data_collector.py)) | Bidirectional heartbeats, automatic gap healing, clock-offset clamping, and off-loop write coalescing |
| **Testing** | `pytest`, `pytest-asyncio`, `httpx`, Next.js `tsc` & production build ([tests/](tests/)) | Causal lookahead audits, WebSocket watchdog & bridge tests, async diagnostics jobs, and full-stack build checks |

---

## Quick Start

> **No API keys required:** Public Delta Exchange India market data, charting, backtesting, Research Lab, and paper trading work out of the box with zero exchange credentials.

### 1. Clone & Configure Environment

```bash
git clone https://github.com/Manish3697/quant-hydra.git
cd quant-hydra
```

Copy `.env.example` to `.env` (leave keys blank unless enabling optional Telegram alerts or CoinGlass enrichment):

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

### 2. Start the FastAPI Backend

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd backend
uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cd backend
uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
```

### 3. Start the Next.js Frontend (New Terminal)

```bash
cd frontend
npm install
npm run dev
```

Open **http://127.0.0.1:3000** in your browser.

*(Optional Windows Silent Launcher: run `launch_quant_hydra_silent.vbs` or `start_quant_hydra.bat` once dependencies are installed and built.)*

### 4. Run Tests & Production Build Check

```bash
# Backend unit & API suite (offline-safe tests)
pytest tests --ignore=tests/test_phase1.py -q --tb=short

# Frontend TypeScript check & production bundle
cd frontend
npx tsc --noEmit
npm run build
```

---

## Roadmap

- [ ] Multi-exchange public feed adapters (Binance Futures / Bybit adapters alongside Delta Exchange India)
- [ ] Exportable Tear-Sheet PDF / CSV reports from Backtest & AI Strategy Lab
- [ ] Custom user strategy plugin loader & interactive strategy scripting sandbox
- [ ] Docker Compose one-command deployment (`backend` + `frontend` + persistent volume)

---

## Disclaimer

**For educational, quantitative research, and paper-trading experimentation only. Not financial advice.**  
Quant Hydra executes zero real-money orders by default and provides no investment, legal, or tax recommendations. Historical backtests, Monte Carlo permutations, and simulated paper-trading metrics do not guarantee future performance.

---

## Contributing & License

Contributions, bug reports, and feature ideas are welcome! Please read [CONTRIBUTING.md](CONTRIBUTING.md), follow the [Code of Conduct](CODE_OF_CONDUCT.md), and review [SECURITY.md](SECURITY.md) for responsible vulnerability reporting.

Released under the [MIT License](LICENSE) — Copyright © 2026 Manish S (`Manish3697`).
