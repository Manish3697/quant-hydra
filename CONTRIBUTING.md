# Contributing to Quant Hydra

Thank you for your interest in contributing to **Quant Hydra**! We welcome bug fixes, causal indicators/strategies, charting refinements, tests, and documentation improvements.

## Getting Started

1. **Fork & clone** the repository and create a feature branch from `main`:
   ```bash
   git checkout -b feat/your-feature-name
   ```
2. **Backend setup (Python 3.12+):**
   ```bash
   python -m venv .venv
   # Windows: .\.venv\Scripts\Activate.ps1
   # macOS/Linux: source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Frontend setup (Node 20+):**
   ```bash
   cd frontend
   npm ci
   ```

## Quality & Testing Checklist

Before opening a Pull Request, please verify:

- **Causal Integrity:** All indicators, features, and strategy signals must be strictly causal (no lookahead bias into future bars).
- **NaN/Infinity Safety:** Backend API payloads must serialize cleanly without `NaN` or `Infinity` values.
- **Zero Secrets or Personal Data:** Never commit `.env`, API keys, Telegram chat IDs, local databases (`*.db`), Parquet data (`*.parquet`), or personal filesystem paths.
- **Backend Tests Pass:**
  ```bash
  pytest tests --ignore=tests/test_phase1.py -q --tb=short
  ```
- **Frontend Builds Cleanly:**
  ```bash
  cd frontend
  npx tsc --noEmit
  npm run build
  ```

## Pull Request Process

1. Keep PRs focused and concise, referencing any related issue number.
2. Include unit tests for new strategies, API routes, or regression fixes under `tests/`.
3. Update `README.md` or `.env.example` (with blank keys only) if your change introduces new setup options.
