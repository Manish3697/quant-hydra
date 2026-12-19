'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ColorType,
  CrosshairMode,
  LineStyle,
  UTCTimestamp,
  createChart,
} from 'lightweight-charts';
import { AlertTriangle, Clock, Cpu, FileSpreadsheet, RefreshCw, ShieldCheck, Square } from 'lucide-react';
import ExitReasonBadge from './ExitReasonBadge';
import TradeDossierModal from './TradeDossierModal';
import { USD_TO_INR } from '../lib/delta';
import {
  BacktestResponse,
  EvolutionJobStatus,
  EvolutionSweepResult,
  PruningMatrixResponse,
  PruningVariant,
  QhsSlopeMode,
  StrategyPromotionRow,
  SymbolCode,
  TimeframeCode,
  ValidationSweepResponse,
} from '../types/trading';

interface BacktestLabProps {
  symbol: SymbolCode;
  resolution: TimeframeCode;
  dark: boolean;
}

const BT_PREFS_KEY = 'qh_bt_prefs';
const USD_PRESETS = [50, 100, 500, 1000, 5000, 10000] as const;
const INR_PRESETS: ReadonlyArray<{ value: number; label: string }> = [
  { value: 5000, label: '₹5k' },
  { value: 10000, label: '₹10k' },
  { value: 25000, label: '₹25k' },
  { value: 85000, label: '₹85k' },
  { value: 500000, label: '₹5,00k' },
];
const LEVERAGE_PRESETS = [1, 5, 10, 20, 50, 100, 200] as const;
const RISK_PRESETS = [1, 2, 5] as const;

function fmt(val: number | null | undefined, d = 2): string {
  if (val === null || val === undefined || isNaN(val)) return '—';
  return val.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
}

function fmtMoney(usd: number | null | undefined, currency: 'USD' | 'INR', d?: number): string {
  if (usd === null || usd === undefined || isNaN(usd)) return '—';
  if (currency === 'INR') {
    const inr = usd * USD_TO_INR;
    const dec = d ?? (Math.abs(inr) < 100 ? 2 : 0);
    return `₹${inr.toLocaleString('en-IN', { minimumFractionDigits: dec, maximumFractionDigits: dec })}`;
  }
  return `$${fmt(usd, d ?? 2)}`;
}

function fmtSignedMoney(usd: number | null | undefined, currency: 'USD' | 'INR', d?: number): string {
  if (usd === null || usd === undefined || isNaN(usd)) return '—';
  const sign = usd >= 0 ? '+' : '-';
  return `${sign}${fmtMoney(Math.abs(usd), currency, d)}`;
}

function fmtIST(ts: number): string {
  return new Date(ts * 1000).toLocaleString('en-IN', {
    timeZone: 'Asia/Kolkata',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}

function normalizeStrategyKey(raw?: string | null): string {
  const val = (raw || '').trim();
  if (!val) return 'rp-strategy';
  const low = val.toLowerCase();
  if (low === 'qhs-strategy' || low === 'qhs_strategy' || low === 'qhs' || low.startsWith('qhs strategy')) {
    return 'qhs-strategy';
  }
  if (low === 'rp-strategy' || low === 'rp_strategy' || low === 'rp' || low.startsWith('rp & orb') || low.startsWith('rp strategy')) {
    return 'rp-strategy';
  }
  if (low === 'brad-goh-market-structure' || low.startsWith('brad goh')) {
    return 'brad-goh-market-structure';
  }
  if (low === 'crt-strategy' || low.startsWith('candle range theory')) {
    return 'crt-strategy';
  }
  if (low === 'session-orb' || low.startsWith('session orb') || low.startsWith('session displacement orb')) {
    return 'session-orb';
  }
  if (low === 'retracement_finder' || low === 'retracement-finder' || low.startsWith('retracement finder')) {
    return 'retracement_finder';
  }
  return val;
}

async function readApiError(res: Response, context: string): Promise<string> {
  const base = `${context} failed (HTTP ${res.status}${res.statusText ? ` ${res.statusText}` : ''})`;
  try {
    const contentType = res.headers.get('content-type') || '';
    const raw = await res.text();
    if (!raw) return base;
    if (contentType.includes('application/json') || raw.trim().startsWith('{')) {
      const parsed = JSON.parse(raw);
      const detail =
        (typeof parsed?.detail === 'string' && parsed.detail.trim()) ||
        (typeof parsed?.error === 'string' && parsed.error.trim());
      if (detail) {
        return `${context}: ${detail} (HTTP ${res.status})`;
      }
    }
    const snippet = raw.replace(/\s+/g, ' ').trim().slice(0, 180);
    return snippet ? `${base}: ${snippet}` : base;
  } catch {
    return base;
  }
}

function formatRequestError(err: unknown, context: string): string {
  if (err instanceof Error) {
    const msg = err.message || '';
    if (err.name === 'AbortError' || /timed out|timeout|aborted/i.test(msg)) {
      return `${context} timed out waiting for the FastAPI backend (/api). Verify uvicorn is running on port 8000 and click Retry.`;
    }
    if (/failed to fetch|networkerror|load failed|network request failed|fetch failed|econnrefused|err_connection/i.test(msg)) {
      return `${context}: Cannot reach backend API via /api proxy (connection refused or dropped). Ensure the FastAPI backend is running on port 8000 and click Retry.`;
    }
    if (msg.trim()) return msg;
  }
  return `${context} failed unexpectedly. Click Retry to verify /api/health and run again.`;
}

export default function BacktestLab({ symbol, resolution, dark }: BacktestLabProps) {
  const eqChartRef = useRef<HTMLDivElement>(null);

  const [currency, setCurrency] = useState<'USD' | 'INR'>('USD');
  const [capitalInputStr, setCapitalInputStr] = useState<string>('10000');
  const [leverageInputStr, setLeverageInputStr] = useState<string>('10');
  const [sizingMode, setSizingMode] = useState<'pct_risk' | 'fixed_margin'>('pct_risk');
  const [riskInputStr, setRiskInputStr] = useState<string>('1');
  const [fixedMarginInputStr, setFixedMarginInputStr] = useState<string>('100');
  const [strategy, setStrategy] = useState<string>('rp-strategy');
  const [qhsSlopeMode, setQhsSlopeMode] = useState<QhsSlopeMode>('ATR');
  const [matrixScope, setMatrixScope] = useState<string>('all');
  const [slMode, setSlMode] = useState<'candle_close' | 'intrabar'>('candle_close');
  const [rrRatio, setRrRatio] = useState<number>(2.5);
  const [atrMult, setAtrMult] = useState<number>(1.5);
  const [adxMin, setAdxMin] = useState<number>(18);
  const [cooldownBars, setCooldownBars] = useState<number>(4);
  const [slippagePct, setSlippagePct] = useState<number>(0.001);
  const [useResearchFilters, setUseResearchFilters] = useState<boolean>(true);
  const [inverseVolSizing, setInverseVolSizing] = useState<boolean>(true);
  const [lossStreakThrottle, setLossStreakThrottle] = useState<boolean>(true);
  const [consensusFilter, setConsensusFilter] = useState<boolean>(false);
  const [strictTrendOnly, setStrictTrendOnly] = useState<boolean>(false);
  const [prefsLoaded, setPrefsLoaded] = useState(false);

  const [backtest, setBacktest] = useState<BacktestResponse | null>(null);
  const [matrix, setMatrix] = useState<PruningMatrixResponse | null>(null);
  const [validationSweep, setValidationSweep] = useState<ValidationSweepResponse | null>(null);
  const [evoJob, setEvoJob] = useState<EvolutionJobStatus | null>(null);
  const [evoResult, setEvoResult] = useState<EvolutionSweepResult | null>(null);
  const evoPollAbortRef = useRef<AbortController | null>(null);
  const [promotions, setPromotions] = useState<StrategyPromotionRow[]>([]);
  const [shadowCount, setShadowCount] = useState<number>(0);
  const [runningBt, setRunningBt] = useState(false);
  const [runningMatrix, setRunningMatrix] = useState(false);
  const [runningSweep, setRunningSweep] = useState(false);
  const [syncing90d, setSyncing90d] = useState(false);
  const [syncNotice, setSyncNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const lastFailedActionRef = useRef<(() => Promise<void>) | null>(null);
  const [dossierOpen, setDossierOpen] = useState(false);
  const [dossierTradeId, setDossierTradeId] = useState<number | null>(null);

  const border = dark ? '#2A2E39' : '#E5E7EB';
  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F9FAFB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const rate = currency === 'INR' ? USD_TO_INR : 1;
  const parsedCapitalDisplay = Number(capitalInputStr);
  const capitalUsd =
    Number.isFinite(parsedCapitalDisplay) && parsedCapitalDisplay > 0
      ? parsedCapitalDisplay / rate
      : 0;
  const parsedLeverage = Math.round(Number(leverageInputStr));
  const leverage =
    Number.isFinite(parsedLeverage) && parsedLeverage >= 1
      ? Math.min(200, parsedLeverage)
      : 10;
  const parsedRisk = Number(riskInputStr);
  const riskPct =
    Number.isFinite(parsedRisk) && parsedRisk > 0 ? Math.min(25, parsedRisk) : 1.0;
  const parsedFixedDisplay = Number(fixedMarginInputStr);
  const fixedMarginUsd =
    Number.isFinite(parsedFixedDisplay) && parsedFixedDisplay > 0
      ? parsedFixedDisplay / rate
      : 0;

  // Load persisted user preferences once on mount
  useEffect(() => {
    try {
      const raw = localStorage.getItem(BT_PREFS_KEY);
      if (raw) {
        const p = JSON.parse(raw);
        const savedCur: 'USD' | 'INR' = p.currency === 'INR' ? 'INR' : 'USD';
        const r = savedCur === 'INR' ? USD_TO_INR : 1;
        setCurrency(savedCur);
        if (typeof p.capitalUsd === 'number' && p.capitalUsd >= 1) {
          setCapitalInputStr(
            savedCur === 'INR'
              ? String(Math.round(p.capitalUsd * r))
              : String(Number(p.capitalUsd.toFixed(2)))
          );
        }
        if (typeof p.leverage === 'number' && p.leverage >= 1 && p.leverage <= 200) {
          setLeverageInputStr(String(Math.round(p.leverage)));
        }
        if (p.sizingMode === 'fixed_margin' || p.sizingMode === 'pct_risk') {
          setSizingMode(p.sizingMode);
        }
        if (typeof p.riskPct === 'number' && p.riskPct > 0 && p.riskPct <= 25) {
          setRiskInputStr(String(p.riskPct));
        }
        if (typeof p.fixedMarginUsd === 'number' && p.fixedMarginUsd > 0) {
          setFixedMarginInputStr(
            savedCur === 'INR'
              ? String(Math.round(p.fixedMarginUsd * r))
              : String(Number(p.fixedMarginUsd.toFixed(2)))
          );
        }
        if (typeof p.strategy === 'string' && p.strategy) setStrategy(normalizeStrategyKey(p.strategy));
        if (p.qhsSlopeMode === 'ATR' || p.qhsSlopeMode === 'Stdev' || p.qhsSlopeMode === 'Linreg') setQhsSlopeMode(p.qhsSlopeMode);
        if (p.slMode === 'intrabar' || p.slMode === 'candle_close') setSlMode(p.slMode);
        if (typeof p.consensusFilter === 'boolean') setConsensusFilter(p.consensusFilter);
        if (typeof p.strictTrendOnly === 'boolean') setStrictTrendOnly(p.strictTrendOnly);
      }
    } catch {
      /* ignore corrupted localStorage */
    } finally {
      setPrefsLoaded(true);
    }
  }, []);

  // Persist user preferences when valid
  useEffect(() => {
    if (!prefsLoaded) return;
    try {
      localStorage.setItem(
        BT_PREFS_KEY,
        JSON.stringify({
          currency,
          capitalUsd: capitalUsd >= 1 ? capitalUsd : 10000,
          leverage,
          sizingMode,
          riskPct,
          fixedMarginUsd: fixedMarginUsd > 0 ? fixedMarginUsd : 100,
          strategy,
          qhsSlopeMode,
          slMode,
          consensusFilter,
          strictTrendOnly,
        })
      );
    } catch {
      /* ignore quota errors */
    }
  }, [prefsLoaded, currency, capitalUsd, leverage, sizingMode, riskPct, fixedMarginUsd, strategy, qhsSlopeMode, slMode, consensusFilter, strictTrendOnly]);

  const switchCurrency = (nextCur: 'USD' | 'INR') => {
    if (nextCur === currency) return;
    const prevRate = currency === 'INR' ? USD_TO_INR : 1;
    const nextRate = nextCur === 'INR' ? USD_TO_INR : 1;
    const curCap = Number(capitalInputStr);
    if (Number.isFinite(curCap) && curCap > 0) {
      const usdVal = curCap / prevRate;
      setCapitalInputStr(
        nextCur === 'INR'
          ? String(Math.round(usdVal * nextRate))
          : String(Number(usdVal.toFixed(2)))
      );
    }
    const curMargin = Number(fixedMarginInputStr);
    if (Number.isFinite(curMargin) && curMargin > 0) {
      const usdMargin = curMargin / prevRate;
      setFixedMarginInputStr(
        nextCur === 'INR'
          ? String(Math.round(usdMargin * nextRate))
          : String(Number(usdMargin.toFixed(2)))
      );
    }
    setCurrency(nextCur);
  };

  const runBacktest = useCallback(
    async (overrides?: Partial<{
      strategy: string;
      slMode: 'candle_close' | 'intrabar';
      rrRatio: number;
      atrMult: number;
      adxMin: number;
    }>) => {
      if (!Number.isFinite(parsedCapitalDisplay) || capitalUsd < 1) {
        setError('Initial capital must be at least $1.00 (or ₹85).');
        return;
      }
      if (!Number.isFinite(Number(leverageInputStr)) || Number(leverageInputStr) < 1 || Number(leverageInputStr) > 200) {
        setError('Leverage must be between 1x and 200x.');
        return;
      }
      if (sizingMode === 'fixed_margin' && (!Number.isFinite(parsedFixedDisplay) || fixedMarginUsd <= 0)) {
        setError('Fixed margin per trade must be greater than 0.');
        return;
      }
      if (sizingMode === 'pct_risk' && (!Number.isFinite(parsedRisk) || parsedRisk <= 0 || parsedRisk > 25)) {
        setError('Risk per trade (%) must be between 0.01% and 25%.');
        return;
      }

      setRunningBt(true);
      setError(null);
      try {
        const activeStrategy = normalizeStrategyKey(overrides?.strategy ?? strategy);
        const res = await fetch('/api/backtest/run', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            symbol,
            resolution,
            strategy: activeStrategy,
            qhs_slope_mode: qhsSlopeMode,
            initial_capital: Number(capitalUsd.toFixed(4)),
            risk_per_trade_pct: sizingMode === 'pct_risk' ? riskPct : 1.0,
            leverage,
            fixed_margin_usd: sizingMode === 'fixed_margin' ? Number(fixedMarginUsd.toFixed(4)) : null,
            sl_mode: overrides?.slMode ?? slMode,
            rr_ratio: overrides?.rrRatio ?? rrRatio,
            atr_sl_mult: overrides?.atrMult ?? atrMult,
            adx_min: overrides?.adxMin ?? adxMin,
            cooldown_bars: cooldownBars,
            slippage_pct: slippagePct,
            use_research_filters: useResearchFilters,
            inverse_vol_sizing: inverseVolSizing,
            loss_streak_throttle: lossStreakThrottle,
            consensus_filter: consensusFilter,
            strict_trend_only: strictTrendOnly,
          }),
        });
        if (!res.ok) throw new Error(await readApiError(res, 'Backtest'));
        const json: BacktestResponse = await res.json();
        setBacktest(json);
      } catch (err) {
        lastFailedActionRef.current = () => runBacktest(overrides);
        setError(formatRequestError(err, 'Backtest'));
      } finally {
        setRunningBt(false);
      }
    },
    [
      symbol,
      resolution,
      strategy,
      qhsSlopeMode,
      parsedCapitalDisplay,
      capitalUsd,
      leverageInputStr,
      leverage,
      sizingMode,
      parsedRisk,
      riskPct,
      parsedFixedDisplay,
      fixedMarginUsd,
      slMode,
      rrRatio,
      atrMult,
      adxMin,
      cooldownBars,
      slippagePct,
      useResearchFilters,
      inverseVolSizing,
      lossStreakThrottle,
      consensusFilter,
      strictTrendOnly,
    ]
  );

  const loadPromotions = useCallback(async () => {
    try {
      const res = await fetch('/api/strategies/promotions');
      if (res.ok) {
        const json = await res.json();
        setPromotions(Array.isArray(json.promotions) ? json.promotions : []);
        setShadowCount(Number(json.shadow_count || 0));
      }
    } catch {
      /* non-fatal */
    }
  }, []);

  const runValidationSweep = async () => {
    setRunningSweep(true);
    setSyncNotice(null);
    setError(null);
    try {
      const res = await fetch('/api/backtest/validation-sweep', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          days: 60,
          resolution,
          sync_before_sweep: true,
          n_insample_perms: 60,
          n_wf_perms: 30,
          strict_trend_only: strictTrendOnly,
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, '60-Day Validation Sweep'));
      const json: ValidationSweepResponse = await res.json();
      setValidationSweep(json);
      setSyncNotice(
        `60-Day Multi-Asset Validation Sweep finished: ${json.promoted_count} LIVE PROMOTED · ${json.research_only_count} RESEARCH ONLY across ${json.symbols.length} assets.`
      );
      loadPromotions();
      runBacktest();
    } catch (err) {
      lastFailedActionRef.current = runValidationSweep;
      setError(formatRequestError(err, '60-Day Validation Sweep'));
    } finally {
      setRunningSweep(false);
    }
  };

  useEffect(() => {
    if (!evoJob || evoJob.status !== 'RUNNING') return;
    let active = true;
    let failures = 0;

    const pollOnce = async () => {
      if (!active) return;
      evoPollAbortRef.current?.abort();
      const ctrl = new AbortController();
      evoPollAbortRef.current = ctrl;
      try {
        const res = await fetch(`/api/backtest/jobs/${evoJob.job_id}`, {
          signal: ctrl.signal,
        });
        if (!res.ok) throw new Error(await readApiError(res, 'Evolution job poll'));
        const statusJson: EvolutionJobStatus = await res.json();
        if (!active || ctrl.signal.aborted) return;
        failures = 0;
        setEvoJob(statusJson);
        if (statusJson.status === 'COMPLETED' && statusJson.result) {
          setEvoResult(statusJson.result);
          setSyncNotice(
            `AI Strategy Evolution completed (${statusJson.result.total_iterations} iterations): ${statusJson.result.promoted_count} LIVE PROMOTED · ${statusJson.result.dropped_count} DROPPED.`
          );
          loadPromotions();
        } else if (statusJson.status === 'FAILED') {
          lastFailedActionRef.current = startEvolutionSweep;
          setError(statusJson.error || 'Evolution sweep failed on backend.');
        }
      } catch (err) {
        if (ctrl.signal.aborted || (err instanceof Error && err.name === 'AbortError')) return;
        failures += 1;
        // Tolerate up to 4 transient poll retries with backoff without flashing errors
        if (failures >= 4 && active) {
          lastFailedActionRef.current = startEvolutionSweep;
          setError(formatRequestError(err, 'Evolution job poll'));
          setEvoJob((prev) => (prev ? { ...prev, status: 'FAILED' } : prev));
        }
      }
    };

    const interval = setInterval(pollOnce, failures > 0 ? 2400 : 1200);
    return () => {
      active = false;
      clearInterval(interval);
      evoPollAbortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evoJob?.job_id, evoJob?.status]);

  const startEvolutionSweep = async () => {
    setSyncNotice(null);
    setError(null);
    try {
      const res = await fetch('/api/backtest/evolution-sweep', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          days: 60,
          symbols: [symbol],
          resolution,
          iterations_per_pair: 250,
          n_mcpt_perms: 40,
          sync_before_sweep: false,
          persist: true,
        }),
      });
      if (!res.ok) throw new Error(await readApiError(res, 'AI Evolution Sweep'));
      const job: EvolutionJobStatus = await res.json();
      setEvoJob({
        ...job,
        completed_iterations: 0,
        current_strategy: 'initializing',
        current_symbol: symbol,
        best_pf_so_far: 0,
      });
    } catch (err) {
      lastFailedActionRef.current = startEvolutionSweep;
      setError(formatRequestError(err, 'AI Evolution Sweep'));
    }
  };

  const cancelEvolutionSweep = async () => {
    if (!evoJob || evoJob.status !== 'RUNNING') return;
    try {
      await fetch(`/api/backtest/jobs/${evoJob.job_id}/cancel`, { method: 'POST' });
      setEvoJob((prev) => (prev ? { ...prev, status: 'CANCELLED' } : prev));
    } catch {
      /* ignore cancel race */
    }
  };

  const runMatrix = useCallback(async () => {
    if (!Number.isFinite(parsedCapitalDisplay) || capitalUsd < 1) {
      setError('Initial capital must be at least $1.00 (or ₹85).');
      return;
    }
    setRunningMatrix(true);
    try {
      const qs = new URLSearchParams({
        resolution,
        strategy: matrixScope,
        initial_capital: String(Number(capitalUsd.toFixed(4))),
        risk_per_trade_pct: String(sizingMode === 'pct_risk' ? riskPct : 1.0),
        leverage: String(leverage),
      });
      if (sizingMode === 'fixed_margin' && fixedMarginUsd > 0) {
        qs.set('fixed_margin_usd', String(Number(fixedMarginUsd.toFixed(4))));
      }
      const res = await fetch(`/api/backtest/pruning-matrix/${symbol}?${qs.toString()}`);
      if (!res.ok) throw new Error(await readApiError(res, 'Pruning matrix'));
      const json: PruningMatrixResponse = await res.json();
      setMatrix(json);
    } catch (err) {
      lastFailedActionRef.current = runMatrix;
      setError(formatRequestError(err, 'Pruning matrix'));
    } finally {
      setRunningMatrix(false);
    }
  }, [symbol, resolution, matrixScope, parsedCapitalDisplay, capitalUsd, sizingMode, riskPct, leverage, fixedMarginUsd]);

  const sync90DayData = async () => {
    setSyncing90d(true);
    setSyncNotice(null);
    setError(null);
    try {
      const res = await fetch('/api/data/sync-history', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ days: 90, resolutions: ['15m', '1h'] }),
      });
      if (!res.ok) throw new Error(await readApiError(res, '90-day data sync'));
      const json = await res.json();
      const okCount = (json.results || []).filter((r: { status: string }) => r.status === 'ok').length;
      setSyncNotice(`Synced 90-day 15m/1h Parquet vault (${okCount} datasets updated across 5 symbols).`);
      runBacktest();
    } catch (err) {
      lastFailedActionRef.current = sync90DayData;
      setError(formatRequestError(err, '90-day data sync'));
    } finally {
      setSyncing90d(false);
    }
  };

  const handleRetry = useCallback(async () => {
    setRetrying(true);
    try {
      const healthRes = await fetch('/api/health', { cache: 'no-store' });
      if (!healthRes.ok) {
        setError(await readApiError(healthRes, 'Backend health check (/api/health)'));
        return;
      }
      setError(null);
      const retryFn = lastFailedActionRef.current ?? (() => runBacktest());
      await retryFn();
    } catch (err) {
      setError(formatRequestError(err, 'Backend health check (/api/health)'));
    } finally {
      setRetrying(false);
    }
  }, [runBacktest]);

  useEffect(() => {
    if (!prefsLoaded) return;
    runBacktest();
    runMatrix();
    loadPromotions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, resolution, prefsLoaded]);

  // Render Equity & Drawdown Chart
  useEffect(() => {
    if (!eqChartRef.current || !backtest || backtest.equity_curve.length === 0) return;

    const chart = createChart(eqChartRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: panelBg },
        textColor: ink,
        fontFamily: "'JetBrains Mono', monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: dark ? '#1E222D' : '#F3F4F6', style: LineStyle.Dotted },
        horzLines: { color: dark ? '#1E222D' : '#F3F4F6', style: LineStyle.Dotted },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: border },
      leftPriceScale: { visible: true, borderColor: border },
      timeScale: {
        borderColor: border,
        timeVisible: true,
        secondsVisible: false,
      },
      localization: {
        timeFormatter: (time: number) => fmtIST(time),
      },
      width: eqChartRef.current.clientWidth,
      height: 280,
    });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const eqSeries = (chart as any).addAreaSeries({
      lineColor: '#059669',
      topColor: 'rgba(5, 150, 105, 0.28)',
      bottomColor: 'rgba(5, 150, 105, 0.02)',
      lineWidth: 2,
      priceScaleId: 'right',
    });

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const ddSeries = (chart as any).addLineSeries({
      color: '#DC2626',
      lineWidth: 1,
      lineStyle: LineStyle.Dashed,
      priceScaleId: 'left',
    });

    eqSeries.setData(
      backtest.equity_curve.map((p) => ({
        time: p.time as UTCTimestamp,
        value: Number((p.equity * rate).toFixed(2)),
      }))
    );

    ddSeries.setData(
      backtest.equity_curve.map((p) => ({
        time: p.time as UTCTimestamp,
        value: -p.drawdown_pct,
      }))
    );

    chart.timeScale().fitContent();

    let disposed = false;
    const observer = new ResizeObserver(() => {
      if (disposed || !eqChartRef.current) return;
      try {
        chart.resize(eqChartRef.current.clientWidth, 280);
      } catch {
        /* ignore resize after dispose */
      }
    });
    observer.observe(eqChartRef.current);

    return () => {
      disposed = true;
      observer.disconnect();
      try { chart.remove(); } catch { /* already removed */ }
    };
  }, [backtest, dark, panelBg, ink, border, rate]);

  const loadVariant = (v: PruningVariant) => {
    const nextStrat = v.strategy ? normalizeStrategyKey(v.strategy) : strategy;
    if (v.strategy) setStrategy(nextStrat);
    setSlMode(v.sl_mode);
    setAtrMult(v.atr_sl_mult);
    setRrRatio(v.rr_ratio);
    setAdxMin(v.adx_min);
    runBacktest({
      strategy: nextStrat,
      slMode: v.sl_mode,
      atrMult: v.atr_sl_mult,
      rrRatio: v.rr_ratio,
      adxMin: v.adx_min,
    });
  };

  const m = backtest?.metrics;
  const lastTradeTime =
    backtest && backtest.trades.length > 0
      ? backtest.trades[backtest.trades.length - 1].exit_time
      : null;
  const latestClosedBarTs =
    backtest?.dataset_end_ts ??
    (backtest && backtest.equity_curve.length > 0
      ? backtest.equity_curve[backtest.equity_curve.length - 1].time
      : 0);
  const isFlatAtEnd =
    !!backtest &&
    (backtest.trades.length === 0 ||
      (lastTradeTime !== null && latestClosedBarTs > 0 && lastTradeTime < latestClosedBarTs));

  const statusPill = (status: 'KEEP' | 'WATCH' | 'DROP') => {
    if (status === 'KEEP') {
      return { color: '#059669', bg: 'rgba(5, 150, 105, 0.12)', border: 'rgba(5, 150, 105, 0.4)' };
    }
    if (status === 'WATCH') {
      return { color: '#D97706', bg: 'rgba(217, 119, 6, 0.12)', border: 'rgba(217, 119, 6, 0.4)' };
    }
    return { color: '#DC2626', bg: 'rgba(220, 38, 38, 0.12)', border: 'rgba(220, 38, 38, 0.4)' };
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 24 }}>
      {/* Header & Controls */}
      <div
        style={{
          background: panelBg,
          border: `1px solid ${border}`,
          borderRadius: 8,
          padding: 20,
          display: 'flex',
          flexDirection: 'column',
          gap: 16,
        }}
      >
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'flex-end',
            justifyContent: 'space-between',
            gap: 16,
          }}
        >
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 14, alignItems: 'flex-end' }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              STRATEGY
              <select
                value={strategy}
                onChange={(e) => setStrategy(e.target.value)}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 12,
                }}
              >
                <option value="rp-strategy">RP &amp; ORB Sweep (15m + 1H Close)</option>
                <option value="qhs-strategy">QHS Strategy (LuxAlgo TL + Liq + FVG)</option>
                <option value="brad-goh-market-structure">Brad Goh Structure</option>
                <option value="crt-strategy">Candle Range Theory (CRT)</option>
                <option value="session-orb">Session ORB (15m IST)</option>
                <option value="retracement_finder">Retracement Finder (Fib OTE + FVG)</option>
                <option value="trend_liquidity_sweep">Phase 2 Trend Sweep</option>
              </select>
            </label>

            {strategy === 'qhs-strategy' && (
              <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
                QHS SLOPE MODE
                <select
                  value={qhsSlopeMode}
                  onChange={(e) => setQhsSlopeMode(e.target.value as QhsSlopeMode)}
                  style={{
                    background: surfaceBg,
                    color: ink,
                    border: `1px solid ${border}`,
                    borderRadius: 6,
                    padding: '7px 10px',
                    fontFamily: 'JetBrains Mono, monospace',
                    fontSize: 12,
                  }}
                >
                  <option value="ATR">ATR</option>
                  <option value="Stdev">Stdev</option>
                  <option value="Linreg">Linreg</option>
                </select>
              </label>
            )}

            {/* Currency Toggle ($ USD / ₹ INR) */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <span style={{ fontSize: 11, color: muted, fontWeight: 600 }}>CURRENCY (1$ = ₹{USD_TO_INR})</span>
              <div style={{ display: 'flex', border: `1px solid ${border}`, borderRadius: 6, overflow: 'hidden' }}>
                {(['USD', 'INR'] as const).map((cur) => (
                  <button
                    key={cur}
                    type="button"
                    onClick={() => switchCurrency(cur)}
                    style={{
                      padding: '7px 12px',
                      border: 'none',
                      fontFamily: 'JetBrains Mono, monospace',
                      fontSize: 12,
                      fontWeight: 700,
                      cursor: 'pointer',
                      background: currency === cur ? (dark ? '#F3F4F6' : '#0A0A0A') : surfaceBg,
                      color: currency === cur ? (dark ? '#0B0E14' : '#FFFFFF') : muted,
                    }}
                  >
                    {cur === 'USD' ? '$ USD' : '₹ INR'}
                  </button>
                ))}
              </div>
            </div>

            {/* Free-type Custom Initial Capital */}
            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              INITIAL CAPITAL ({currency === 'INR' ? '₹' : '$'})
              <input
                type="number"
                inputMode="decimal"
                step="any"
                min={1}
                value={capitalInputStr}
                onChange={(e) => setCapitalInputStr(e.target.value)}
                placeholder={currency === 'INR' ? 'e.g. 10000' : 'e.g. 500'}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  width: 132,
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 13,
                }}
              />
            </label>

            {/* Position Sizing (% Risk / Fixed Margin) */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <span style={{ fontSize: 11, color: muted, fontWeight: 600 }}>POSITION SIZING</span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <div style={{ display: 'flex', border: `1px solid ${border}`, borderRadius: 6, overflow: 'hidden' }}>
                    <button
                      type="button"
                      onClick={() => setSizingMode('pct_risk')}
                      style={{
                        padding: '7px 9px',
                        border: 'none',
                        fontSize: 11,
                        fontWeight: 700,
                        cursor: 'pointer',
                        background: sizingMode === 'pct_risk' ? '#2563EB' : surfaceBg,
                        color: sizingMode === 'pct_risk' ? '#FFFFFF' : muted,
                      }}
                    >
                      % Risk
                    </button>
                    <button
                      type="button"
                      onClick={() => setSizingMode('fixed_margin')}
                      style={{
                        padding: '7px 9px',
                        border: 'none',
                        fontSize: 11,
                        fontWeight: 700,
                        cursor: 'pointer',
                        background: sizingMode === 'fixed_margin' ? '#2563EB' : surfaceBg,
                        color: sizingMode === 'fixed_margin' ? '#FFFFFF' : muted,
                      }}
                    >
                      Fixed Margin ({currency === 'INR' ? '₹' : '$'})
                    </button>
                  </div>

                  {sizingMode === 'pct_risk' ? (
                    <input
                      type="number"
                      step="any"
                      min={0.1}
                      max={25}
                      value={riskInputStr}
                      onChange={(e) => setRiskInputStr(e.target.value)}
                      title="Equity Risk % per trade"
                      style={{
                        background: surfaceBg,
                        color: ink,
                        border: `1px solid ${border}`,
                        borderRadius: 6,
                        padding: '7px 8px',
                        width: 72,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 13,
                      }}
                    />
                  ) : (
                    <input
                      type="number"
                      step="any"
                      min={1}
                      value={fixedMarginInputStr}
                      onChange={(e) => setFixedMarginInputStr(e.target.value)}
                      title={`Fixed margin (${currency}) committed per trade`}
                      style={{
                        background: surfaceBg,
                        color: ink,
                        border: `1px solid ${border}`,
                        borderRadius: 6,
                        padding: '7px 8px',
                        width: 96,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 13,
                      }}
                    />
                  )}
                </div>
              </div>
          </div>

          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
            <button
              onClick={() => runBacktest()}
              disabled={runningBt}
              style={{
                background: dark ? '#F3F4F6' : '#0A0A0A',
                color: dark ? '#0B0E14' : '#FFFFFF',
                border: 'none',
                borderRadius: 6,
                padding: '9px 16px',
                fontSize: 12,
                fontWeight: 600,
                cursor: runningBt ? 'wait' : 'pointer',
              }}
            >
              {runningBt ? 'Running…' : 'Run Backtest'}
            </button>

            {evoJob?.status === 'RUNNING' ? (
              <button
                type="button"
                onClick={cancelEvolutionSweep}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  background: 'rgba(220, 38, 38, 0.14)',
                  color: '#DC2626',
                  border: '1px solid rgba(220, 38, 38, 0.45)',
                  borderRadius: 6,
                  padding: '9px 14px',
                  fontSize: 12,
                  fontWeight: 700,
                  cursor: 'pointer',
                }}
              >
                <Square size={12} />
                <span>Cancel ({evoJob.completed_iterations}/{evoJob.total_iterations})</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={startEvolutionSweep}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  background: 'rgba(37, 99, 235, 0.14)',
                  color: '#2563EB',
                  border: '1px solid rgba(37, 99, 235, 0.45)',
                  borderRadius: 6,
                  padding: '9px 14px',
                  fontSize: 12,
                  fontWeight: 700,
                  cursor: 'pointer',
                }}
                title="Optimize all 8 strategies across SL diagnostics, liquidations & cross-regime TP consistency"
              >
                <Cpu size={14} />
                <span>Run AI Strategy Evolution</span>
              </button>
            )}

            <button
              onClick={runMatrix}
              disabled={runningMatrix}
              style={{
                background: surfaceBg,
                color: ink,
                border: `1px solid ${border}`,
                borderRadius: 6,
                padding: '9px 14px',
                fontSize: 12,
                fontWeight: 600,
                cursor: runningMatrix ? 'wait' : 'pointer',
              }}
            >
              {runningMatrix ? 'Sweeping…' : 'Sweep Matrix'}
            </button>
            <button
              onClick={runValidationSweep}
              disabled={runningSweep}
              style={{
                background: 'rgba(38, 166, 154, 0.12)',
                color: '#26A69A',
                border: '1px solid rgba(38, 166, 154, 0.45)',
                borderRadius: 6,
                padding: '9px 14px',
                fontSize: 12,
                fontWeight: 700,
                cursor: runningSweep ? 'wait' : 'pointer',
                display: 'inline-flex',
                alignItems: 'center',
                gap: 6,
              }}
            >
              <ShieldCheck size={14} />
              <span>{runningSweep ? 'Running 60d Sweep…' : '60-Day Multi-Asset Validation Sweep'}</span>
            </button>
            <button
              onClick={sync90DayData}
              disabled={syncing90d}
              style={{
                background: surfaceBg,
                color: '#2962FF',
                border: `1px solid ${border}`,
                borderRadius: 6,
                padding: '9px 14px',
                fontSize: 12,
                fontWeight: 600,
                cursor: syncing90d ? 'wait' : 'pointer',
              }}
            >
              {syncing90d ? 'Syncing 90d Vault…' : 'Sync 90-Day Multi-Asset Data'}
            </button>
          </div>
        </div>

        {/* Advanced Execution, Survival & Research Parameters Row */}
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: 14,
            alignItems: 'flex-end',
            paddingTop: 12,
            borderTop: `1px solid ${border}`,
          }}
        >
            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              MATRIX SWEEP SCOPE
              <select
                value={matrixScope}
                onChange={(e) => setMatrixScope(e.target.value)}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 12,
                }}
              >
                <option value="all">All Surviving Strategies</option>
                <option value="qhs-strategy">QHS Strategy Variants</option>
                <option value="rp-strategy">RP Strategy Variants</option>
                <option value="brad-goh-market-structure">Brad Goh Variants</option>
                <option value="session-orb">Session ORB Variants</option>
                <option value="retracement_finder">Retracement Finder Variants</option>
                <option value="trend_liquidity_sweep">Phase 2 Variants</option>
              </select>
            </label>

            {/* Leverage Selector (1x-200x) */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <span style={{ fontSize: 11, color: muted, fontWeight: 600 }}>LEVERAGE (1x–200x)</span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <select
                  value={LEVERAGE_PRESETS.includes(leverage as (typeof LEVERAGE_PRESETS)[number]) ? leverage : 'custom'}
                  onChange={(e) => {
                    if (e.target.value !== 'custom') setLeverageInputStr(e.target.value);
                  }}
                  style={{
                    background: surfaceBg,
                    color: ink,
                    border: `1px solid ${border}`,
                    borderRadius: 6,
                    padding: '7px 8px',
                    fontFamily: 'JetBrains Mono, monospace',
                    fontSize: 12,
                  }}
                >
                  {LEVERAGE_PRESETS.map((l) => (
                    <option key={l} value={l}>{l}x</option>
                  ))}
                  <option value="custom">Custom</option>
                </select>
                <input
                  type="number"
                  min={1}
                  max={200}
                  step={1}
                  value={leverageInputStr}
                  onChange={(e) => setLeverageInputStr(e.target.value)}
                  style={{
                    background: surfaceBg,
                    color: ink,
                    border: `1px solid ${border}`,
                    borderRadius: 6,
                    padding: '7px 8px',
                    width: 68,
                    fontFamily: 'JetBrains Mono, monospace',
                    fontSize: 13,
                  }}
                />
              </div>
            </div>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              SL EXECUTION MODE
              <select
                value={slMode}
                onChange={(e) => setSlMode(e.target.value as 'candle_close' | 'intrabar')}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 13,
                }}
              >
                <option value="candle_close">Candle-Close (2x Hard Cap)</option>
                <option value="intrabar">Intrabar Wick Stop</option>
              </select>
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              R:R TARGET
              <select
                value={rrRatio}
                onChange={(e) => setRrRatio(Number(e.target.value))}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 13,
                }}
              >
                <option value={2.0}>1 : 2.0</option>
                <option value={2.5}>1 : 2.5</option>
                <option value={3.0}>1 : 3.0</option>
              </select>
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              ATR SL MULT
              <select
                value={atrMult}
                onChange={(e) => setAtrMult(Number(e.target.value))}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 13,
                }}
              >
                <option value={1.2}>1.2x ATR</option>
                <option value={1.5}>1.5x ATR</option>
                <option value={2.0}>2.0x ATR</option>
              </select>
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              ADX MIN
              <select
                value={adxMin}
                onChange={(e) => setAdxMin(Number(e.target.value))}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 13,
                }}
              >
                <option value={18}>18</option>
                <option value={22}>22</option>
              </select>
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              COOLDOWN BARS
              <select
                value={cooldownBars}
                onChange={(e) => setCooldownBars(Number(e.target.value))}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 12,
                }}
              >
                <option value={0}>0 bars</option>
                <option value={3}>3 bars</option>
                <option value={4}>4 bars</option>
                <option value={5}>5 bars</option>
              </select>
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11, color: muted, fontWeight: 600 }}>
              SLIPPAGE
              <select
                value={slippagePct}
                onChange={(e) => setSlippagePct(Number(e.target.value))}
                style={{
                  background: surfaceBg,
                  color: ink,
                  border: `1px solid ${border}`,
                  borderRadius: 6,
                  padding: '7px 10px',
                  fontFamily: 'JetBrains Mono, monospace',
                  fontSize: 12,
                }}
              >
                <option value={0.0005}>0.05%</option>
                <option value={0.001}>0.10%</option>
                <option value={0.0025}>0.25%</option>
              </select>
            </label>

            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11, color: ink, fontWeight: 600, paddingBottom: 8, cursor: 'pointer' }}>
              <input type="checkbox" checked={useResearchFilters} onChange={(e) => setUseResearchFilters(e.target.checked)} />
              EMA200 / IBS / LogVol
            </label>

            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11, color: ink, fontWeight: 600, paddingBottom: 8, cursor: 'pointer' }}>
              <input type="checkbox" checked={inverseVolSizing} onChange={(e) => setInverseVolSizing(e.target.checked)} />
              Inv-Vol Size (1/σ)
            </label>

            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11, color: ink, fontWeight: 600, paddingBottom: 8, cursor: 'pointer' }}>
              <input type="checkbox" checked={lossStreakThrottle} onChange={(e) => setLossStreakThrottle(e.target.checked)} />
              3-Loss 50% Step-Down
            </label>
          </div>

        {/* Quick Capital & Risk Presets Row */}
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            paddingTop: 12,
            borderTop: `1px solid ${border}`,
          }}
        >
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 6 }}>
            <span style={{ fontSize: 10, fontWeight: 700, color: muted, marginRight: 4 }}>
              QUICK CAPITAL:
            </span>
            {currency === 'USD'
              ? USD_PRESETS.map((amt) => {
                  const active = Math.abs(Number(capitalInputStr) - amt) < 0.01;
                  return (
                    <button
                      key={amt}
                      type="button"
                      onClick={() => setCapitalInputStr(String(amt))}
                      style={{
                        padding: '4px 9px',
                        borderRadius: 5,
                        border: `1px solid ${active ? '#2563EB' : border}`,
                        background: active ? 'rgba(37,99,235,0.14)' : surfaceBg,
                        color: active ? '#2563EB' : ink,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 11,
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      ${amt.toLocaleString('en-US')}
                    </button>
                  );
                })
              : INR_PRESETS.map((p) => {
                  const active = Math.abs(Number(capitalInputStr) - p.value) < 1;
                  return (
                    <button
                      key={p.value}
                      type="button"
                      onClick={() => setCapitalInputStr(String(p.value))}
                      style={{
                        padding: '4px 9px',
                        borderRadius: 5,
                        border: `1px solid ${active ? '#2563EB' : border}`,
                        background: active ? 'rgba(37,99,235,0.14)' : surfaceBg,
                        color: active ? '#2563EB' : ink,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 11,
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      {p.label}
                    </button>
                  );
                })}
            <span style={{ fontSize: 11, color: muted, fontFamily: 'JetBrains Mono, monospace', marginLeft: 6 }}>
              ≈ {currency === 'INR' ? fmtMoney(capitalUsd, 'USD') : fmtMoney(capitalUsd, 'INR', 0)}
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            {sizingMode === 'pct_risk' && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <span style={{ fontSize: 10, fontWeight: 700, color: muted }}>RISK PRESETS:</span>
                {RISK_PRESETS.map((r) => {
                  const active = Math.abs(Number(riskInputStr) - r) < 0.01;
                  return (
                    <button
                      key={r}
                      type="button"
                      onClick={() => setRiskInputStr(String(r))}
                      style={{
                        padding: '4px 8px',
                        borderRadius: 5,
                        border: `1px solid ${active ? '#2563EB' : border}`,
                        background: active ? 'rgba(37,99,235,0.14)' : surfaceBg,
                        color: active ? '#2563EB' : ink,
                        fontFamily: 'JetBrains Mono, monospace',
                        fontSize: 11,
                        fontWeight: 600,
                        cursor: 'pointer',
                      }}
                    >
                      {r}%
                    </button>
                  );
                })}
              </div>
            )}

            <label
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 7,
                padding: '5px 10px',
                borderRadius: 6,
                border: `1px solid ${consensusFilter ? '#2563EB' : border}`,
                background: consensusFilter ? 'rgba(37,99,235,0.14)' : surfaceBg,
                color: consensusFilter ? '#2563EB' : ink,
                fontSize: 11,
                fontWeight: 700,
                cursor: 'pointer',
                userSelect: 'none',
              }}
              title="Filter historical signals through Kronos + MiroFish Swarm + TradingAgents Committee"
            >
              <input
                type="checkbox"
                checked={consensusFilter}
                onChange={(e) => setConsensusFilter(e.target.checked)}
                style={{ accentColor: '#2563EB', cursor: 'pointer' }}
              />
              Require Multi-Model Consensus
            </label>

            <label
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 7,
                padding: '5px 10px',
                borderRadius: 6,
                border: `1px solid ${strictTrendOnly ? '#059669' : border}`,
                background: strictTrendOnly ? 'rgba(5,150,105,0.14)' : surfaceBg,
                color: strictTrendOnly ? '#059669' : ink,
                fontSize: 11,
                fontWeight: 700,
                cursor: 'pointer',
                userSelect: 'none',
              }}
              title="Block all counter-trend trades and require Major + Minor Trend Alignment"
            >
              <input
                type="checkbox"
                checked={strictTrendOnly}
                onChange={(e) => setStrictTrendOnly(e.target.checked)}
                style={{ accentColor: '#059669', cursor: 'pointer' }}
              />
              Strict Trend-Only
            </label>
          </div>
        </div>
      </div>

      {/* Dataset Coverage Pill & Strategy Flat Readout */}
      {backtest && backtest.dataset_end_ist && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 8,
              padding: '7px 13px',
              borderRadius: 999,
              background: 'rgba(217, 119, 6, 0.1)',
              border: '1px solid rgba(217, 119, 6, 0.35)',
              color: dark ? '#FBBF24' : '#B45309',
              fontSize: 12,
              fontFamily: 'JetBrains Mono, monospace',
              fontWeight: 600,
            }}
          >
            <Clock size={13} strokeWidth={2} />
            <span>
              Tested Window: {backtest.dataset_start_ist} → {backtest.dataset_end_ist} ({backtest.closed_bars_count ?? 0} closed bars)
            </span>
          </div>

          <div
            style={{
              padding: '7px 13px',
              borderRadius: 999,
              background: backtest.promotion_status?.promoted_to_live
                ? 'rgba(5, 150, 105, 0.14)'
                : 'rgba(217, 119, 6, 0.12)',
              border: `1px solid ${
                backtest.promotion_status?.promoted_to_live
                  ? 'rgba(5, 150, 105, 0.45)'
                  : 'rgba(217, 119, 6, 0.4)'
              }`,
              color: backtest.promotion_status?.promoted_to_live ? '#059669' : '#D97706',
              fontSize: 12,
              fontFamily: 'JetBrains Mono, monospace',
              fontWeight: 700,
            }}
            title="Hard Promotion Gate: IS PF >= 1.25, OOS WF PF >= 1.20, IS MCPT p <= 0.01, WF MCPT p <= 0.05"
          >
            {backtest.promotion_status?.promoted_to_live ? 'LIVE PROMOTED' : 'RESEARCH ONLY'} ·{' '}
            {strictTrendOnly ? 'STRICT TREND-ONLY' : 'TIERED TREND GATE'}
          </div>

          {m?.consensus_filter && (
            <div
              style={{
                padding: '7px 13px',
                borderRadius: 999,
                background: 'rgba(37, 99, 235, 0.1)',
                border: '1px solid rgba(37, 99, 235, 0.35)',
                color: '#2563EB',
                fontSize: 12,
                fontFamily: 'JetBrains Mono, monospace',
                fontWeight: 600,
              }}
            >
              Consensus Filter: Approved {m.consensus_approved ?? 0} / {m.consensus_evaluated ?? 0} (Vetoed {m.consensus_vetoed ?? 0})
            </div>
          )}

          {isFlatAtEnd && (
            <div
              style={{
                padding: '7px 13px',
                borderRadius: 999,
                background: surfaceBg,
                border: `1px solid ${border}`,
                color: muted,
                fontSize: 12,
                fontFamily: 'JetBrains Mono, monospace',
              }}
            >
              {lastTradeTime !== null
                ? `Strategy is currently flat after ${fmtIST(lastTradeTime)} — waiting for valid entry conditions (ADX / Session / Structure).`
                : 'Strategy is currently flat across the tested window — waiting for valid entry conditions (ADX / Session / Structure).'}
            </div>
          )}
        </div>
      )}

      {syncNotice && (
        <div
          style={{
            padding: '10px 14px',
            borderRadius: 8,
            background: 'rgba(5,150,105,0.1)',
            border: '1px solid rgba(5,150,105,0.35)',
            color: '#059669',
            fontSize: 12,
            fontFamily: 'JetBrains Mono, monospace',
          }}
        >
          {syncNotice}
        </div>
      )}

      {/* Live AI Strategy Evolution Progress & Simple Summary */}
      {(evoJob?.status === 'RUNNING' || evoResult) && (
        <div className="chart-container" style={{ padding: 16 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Cpu size={15} style={{ color: '#2563EB' }} />
              <span style={{ fontSize: 13, fontWeight: 700 }}>
                AI Strategy Evolution {evoJob?.status === 'RUNNING' ? `(${evoJob.current_symbol} · ${evoJob.current_strategy})` : 'Summary'}
              </span>
              {evoResult && (
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    fontFamily: 'JetBrains Mono, monospace',
                    padding: '2px 8px',
                    borderRadius: 999,
                    background: evoResult.promoted_count > 0 ? 'rgba(5,150,105,0.14)' : 'rgba(217,119,6,0.14)',
                    color: evoResult.promoted_count > 0 ? '#059669' : '#D97706',
                    border: `1px solid ${evoResult.promoted_count > 0 ? 'rgba(5,150,105,0.4)' : 'rgba(217,119,6,0.4)'}`,
                  }}
                >
                  {evoResult.promoted_count > 0 ? `${evoResult.promoted_count} LIVE PROMOTED` : `0 PROMOTED · ${evoResult.dropped_count} DROPPED`}
                </span>
              )}
            </div>
            {evoJob && (
              <span style={{ fontSize: 12, fontFamily: 'JetBrains Mono, monospace', color: muted }}>
                Iteration {evoJob.completed_iterations} / {evoJob.total_iterations}
                {evoJob.best_pf_so_far > 0 ? ` · Best PF ${fmt(evoJob.best_pf_so_far, 2)}` : ''}
              </span>
            )}
          </div>
          {evoJob?.status === 'RUNNING' && (
            <div style={{ width: '100%', height: 7, borderRadius: 4, background: surfaceBg, overflow: 'hidden', marginTop: 10 }}>
              <div
                style={{
                  width: `${evoJob.total_iterations > 0 ? Math.min(100, (evoJob.completed_iterations / evoJob.total_iterations) * 100) : 5}%`,
                  height: '100%',
                  background: '#2563EB',
                  transition: 'width 200ms ease',
                }}
              />
            </div>
          )}
          {evoResult && (
            <div style={{ fontSize: 12, color: ink, marginTop: 8, lineHeight: 1.45 }}>
              Dominant Stop-Loss failure cause was <b>{evoResult.sl_diagnosis_summary.dominant_cause}</b> — mutated parameters across generations and retained only variants beating 1.30 PF across active regimes + MCPT gates.
            </div>
          )}
        </div>
      )}

      {error && (
        <div
          role="alert"
          data-testid="backtest-error-banner"
          style={{
            padding: '12px 16px',
            borderRadius: 8,
            background: 'rgba(220,38,38,0.1)',
            border: '1px solid rgba(220,38,38,0.4)',
            color: '#DC2626',
            fontSize: 12.5,
            fontFamily: 'JetBrains Mono, monospace',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 1, minWidth: 220 }}>
            <AlertTriangle size={15} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
          <button
            type="button"
            data-testid="backtest-retry-button"
            onClick={handleRetry}
            disabled={retrying}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '6px 12px',
              borderRadius: 6,
              border: '1px solid rgba(220,38,38,0.5)',
              background: 'rgba(220,38,38,0.14)',
              color: '#DC2626',
              fontSize: 11.5,
              fontWeight: 700,
              cursor: retrying ? 'wait' : 'pointer',
              fontFamily: 'JetBrains Mono, monospace',
            }}
          >
            <RefreshCw size={13} className={retrying ? 'animate-spin' : ''} />
            <span>{retrying ? 'Checking /api/health…' : 'Retry'}</span>
          </button>
        </div>
      )}

      {/* Metrics Cards + Survival Gate Bar */}
      {m && (
        <>
          <div
            style={{
              padding: '10px 14px',
              borderRadius: 8,
              background: m.survival_gate?.passed ? 'rgba(38, 166, 154, 0.1)' : 'rgba(239, 83, 80, 0.08)',
              border: `1px solid ${m.survival_gate?.passed ? 'rgba(38, 166, 154, 0.4)' : 'rgba(239, 83, 80, 0.35)'}`,
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 10,
              fontSize: 12,
              fontFamily: 'JetBrains Mono, monospace',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 700,
                  padding: '3px 8px',
                  borderRadius: 4,
                  background: m.survival_gate?.passed ? '#26A69A' : '#EF5350',
                  color: '#FFFFFF',
                }}
              >
                {m.survival_gate?.passed ? 'SURVIVAL GATE PASSED' : 'SURVIVAL GATE FLAGGED'}
              </span>
              <span style={{ color: ink }}>
                Gate: PF ≥ 1.35 · Net P&amp;L &gt; 0 · Trades ≥ 30 · OOS/IS Sharpe ≥ 0.50 · MC P95 DD ≤ 30%
              </span>
            </div>
            {m.survival_gate && !m.survival_gate.passed && m.survival_gate.reasons.length > 0 && (
              <span style={{ fontSize: 11, color: '#EF5350' }}>
                {m.survival_gate.reasons.join(' · ')}
              </span>
            )}
          </div>

          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))',
              gap: 14,
            }}
          >
          <div className="stat-card">
            <div style={{ fontSize: 11, color: muted, fontWeight: 600, textTransform: 'uppercase' }}>Net PnL (After Fees + 18% GST)</div>
            <div
              style={{
                fontSize: 22,
                fontWeight: 700,
                fontFamily: 'JetBrains Mono, monospace',
                color: (m.net_pnl_after_gst_usd ?? m.net_pnl_usd) >= 0 ? '#059669' : '#DC2626',
                marginTop: 6,
              }}
            >
              {fmtSignedMoney(m.net_pnl_after_gst_usd ?? m.net_pnl_usd, currency)}
            </div>
            <div style={{ fontSize: 11, color: muted, marginTop: 4 }}>
              Pre-GST: {fmtSignedMoney(m.net_pnl_usd, currency)} · GST: {fmtMoney(m.gst_usd, currency)}
            </div>
          </div>

          <div className="stat-card">
            <div style={{ fontSize: 11, color: muted, fontWeight: 600, textTransform: 'uppercase' }}>Sortino &amp; Calmar</div>
            <div style={{ fontSize: 22, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 6 }}>
              {fmt(m.sortino_ratio, 2)} / {fmt(m.calmar_ratio, 2)}
            </div>
            <div style={{ fontSize: 11, color: muted, marginTop: 4 }}>
              {m.interpretations?.sortino_ratio || `Sharpe: ${fmt(m.sharpe_ratio, 2)}`}
            </div>
          </div>

          <div className="stat-card">
            <div style={{ fontSize: 11, color: muted, fontWeight: 600, textTransform: 'uppercase' }}>Profit Factor &amp; WR</div>
            <div
              style={{
                fontSize: 22,
                fontWeight: 700,
                fontFamily: 'JetBrains Mono, monospace',
                color: m.profit_factor >= 1.3 ? '#059669' : m.profit_factor >= 1 ? '#D97706' : '#DC2626',
                marginTop: 6,
              }}
            >
              {fmt(m.profit_factor, 2)} · {fmt(m.win_rate_pct, 1)}%
            </div>
            <div style={{ fontSize: 11, color: muted, marginTop: 4 }}>
              {m.winning_trades}W / {m.losing_trades}L ({m.total_trades} trades)
            </div>
          </div>

          <div className="stat-card">
            <div style={{ fontSize: 11, color: muted, fontWeight: 600, textTransform: 'uppercase' }}>Max Drawdown</div>
            <div style={{ fontSize: 22, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#DC2626', marginTop: 6 }}>
              -{fmt(m.max_drawdown_pct, 2)}%
            </div>
            <div style={{ fontSize: 11, color: muted, marginTop: 4 }}>
              -{fmtMoney(m.max_drawdown_usd, currency)} · {m.interpretations?.calmar_ratio || 'Peak-to-trough'}
            </div>
          </div>

          <div className="stat-card">
            <div style={{ fontSize: 11, color: muted, fontWeight: 600, textTransform: 'uppercase' }}>Expectancy ({currency === 'INR' ? '₹' : '$'} / R)</div>
            <div
              style={{
                fontSize: 22,
                fontWeight: 700,
                fontFamily: 'JetBrains Mono, monospace',
                color: m.expectancy_usd >= 0 ? '#059669' : '#DC2626',
                marginTop: 6,
              }}
            >
              {fmtSignedMoney(m.expectancy_usd, currency)} ({fmt(m.expectancy_r, 2)}R)
            </div>
            <div style={{ fontSize: 11, color: muted, marginTop: 4 }}>
              MFE +{fmt(m.avg_mfe_r, 2)}R / MAE -{fmt(m.avg_mae_r, 2)}R
            </div>
          </div>

          <div className="stat-card">
            <div style={{ fontSize: 11, color: muted, fontWeight: 600, textTransform: 'uppercase' }}>Total Fees + 18% GST</div>
            <div style={{ fontSize: 22, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', marginTop: 6 }}>
              {fmtMoney(m.total_fees_with_gst_usd ?? m.total_fees_usd, currency)}
            </div>
            <div style={{ fontSize: 11, color: muted, marginTop: 4 }}>
              Base {fmtMoney(m.total_fees_usd, currency)} + GST {fmtMoney(m.gst_usd, currency)}
            </div>
          </div>
        </div>
        </>
      )}

      {/* Walk-Forward Validation (70/30) & 1,000-Run Monte Carlo */}
      {backtest && (backtest.walk_forward || backtest.monte_carlo) && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(380px, 1fr))', gap: 16 }}>
          {backtest.walk_forward && (
            <div className="chart-container" style={{ padding: 18 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                <span style={{ fontSize: 13, fontWeight: 700 }}>Walk-Forward Validation (70% IS / 30% OOS)</span>
                {backtest.walk_forward.available && (
                  <span
                    style={{
                      fontSize: 10,
                      fontWeight: 700,
                      fontFamily: 'JetBrains Mono, monospace',
                      padding: '3px 8px',
                      borderRadius: 4,
                      color: backtest.walk_forward.passed ? '#059669' : '#DC2626',
                      background: backtest.walk_forward.passed ? 'rgba(5,150,105,0.12)' : 'rgba(220,38,38,0.12)',
                    }}
                  >
                    {backtest.walk_forward.passed ? 'OOS VALIDATED' : 'OOS DEGRADED'}
                  </span>
                )}
              </div>
              {backtest.walk_forward.available && backtest.walk_forward.in_sample && backtest.walk_forward.out_of_sample ? (
                <>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                    {[
                      { title: `In-Sample (${backtest.walk_forward.train_bars} bars)`, d: backtest.walk_forward.in_sample },
                      { title: `Out-of-Sample (${backtest.walk_forward.test_bars} bars)`, d: backtest.walk_forward.out_of_sample },
                    ].map((blk) => (
                      <div key={blk.title} style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: 10 }}>
                        <div style={{ fontSize: 11, fontWeight: 700, color: muted }}>{blk.title}</div>
                        <div style={{ fontSize: 15, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: blk.d.net_pnl_usd >= 0 ? '#059669' : '#DC2626', marginTop: 4 }}>
                          {fmtSignedMoney(blk.d.net_pnl_usd, currency)}
                        </div>
                        <div style={{ fontSize: 11, color: muted, marginTop: 2 }}>
                          PF {fmt(blk.d.profit_factor, 2)} · WR {fmt(blk.d.win_rate_pct, 1)}% · {blk.d.total_trades}T
                        </div>
                      </div>
                    ))}
                  </div>
                  <div style={{ fontSize: 11, color: muted, marginTop: 10, fontFamily: 'JetBrains Mono, monospace' }}>
                    {backtest.walk_forward.verdict}
                  </div>
                </>
              ) : (
                <div style={{ fontSize: 12, color: muted }}>{backtest.walk_forward.reason || 'Unavailable'}</div>
              )}
            </div>
          )}

          {backtest.monte_carlo && (
            <div className="chart-container" style={{ padding: 18 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                <span style={{ fontSize: 13, fontWeight: 700 }}>Monte Carlo Simulator ({backtest.monte_carlo.n_runs} Runs)</span>
                <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: backtest.monte_carlo.risk_of_ruin_pct > 5 ? '#DC2626' : '#059669', fontWeight: 700 }}>
                  Ruin Risk: {fmt(backtest.monte_carlo.risk_of_ruin_pct, 1)}%
                </span>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8, marginBottom: 10 }}>
                <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: 8 }}>
                  <div style={{ fontSize: 10, color: muted }}>MEDIAN EQUITY</div>
                  <div style={{ fontSize: 14, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>{fmtMoney(backtest.monte_carlo.median_final_equity, currency)}</div>
                </div>
                <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: 8 }}>
                  <div style={{ fontSize: 10, color: muted }}>P05 – P95 RANGE</div>
                  <div style={{ fontSize: 12, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>
                    {fmtMoney(backtest.monte_carlo.p05_final_equity, currency, 0)}–{fmtMoney(backtest.monte_carlo.p95_final_equity, currency, 0)}
                  </div>
                </div>
                <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: 8 }}>
                  <div style={{ fontSize: 10, color: muted }}>P95 MAX DD</div>
                  <div style={{ fontSize: 14, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: '#DC2626' }}>
                    -{fmt(backtest.monte_carlo.p95_max_drawdown_pct, 2)}%
                  </div>
                </div>
              </div>
              {backtest.monte_carlo.distribution.length > 0 && (
                <div style={{ display: 'flex', alignItems: 'flex-end', gap: 4, height: 56, paddingTop: 6 }}>
                  {(() => {
                    const maxC = Math.max(1, ...backtest.monte_carlo!.distribution.map((b) => b.count));
                    return backtest.monte_carlo!.distribution.map((b, idx) => (
                      <div
                        key={idx}
                        title={`${b.range}: ${b.count} runs`}
                        style={{
                          flex: 1,
                          height: `${Math.max(8, (b.count / maxC) * 100)}%`,
                          background: b.midpoint >= capitalUsd ? '#059669' : '#DC2626',
                          opacity: 0.8,
                          borderRadius: '2px 2px 0 0',
                        }}
                      />
                    ));
                  })()}
                </div>
              )}
              <div style={{ fontSize: 11, color: muted, marginTop: 8, fontFamily: 'JetBrains Mono, monospace' }}>
                {backtest.monte_carlo.interpretation}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Equity & Drawdown Chart */}
      <div className="chart-container">
        <div
          style={{
            padding: '12px 18px',
            borderBottom: `1px solid ${border}`,
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <span style={{ fontSize: 13, fontWeight: 600 }}>
            Equity Curve &amp; Drawdown ({symbol} · {resolution})
          </span>
          <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: muted }}>
            <span style={{ color: '#059669' }}>■ Equity ({currency === 'INR' ? '₹' : '$'})</span> · <span style={{ color: '#DC2626' }}>-- Drawdown (%)</span>
          </span>
        </div>
        <div ref={eqChartRef} style={{ width: '100%', height: 280 }} />
      </div>

      {/* Session & Regime Breakdown */}
      {backtest && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 16 }}>
          <div className="chart-container" style={{ padding: 16 }}>
            <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 12, textTransform: 'uppercase', color: muted }}>
              Session Breakdown
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 10 }}>
              {Object.entries(backtest.session_breakdown).map(([sess, st]) => (
                <div key={sess} style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: '10px 12px' }}>
                  <div style={{ fontSize: 11, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>{sess}</div>
                  <div style={{ fontSize: 14, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: st.net_pnl_usd >= 0 ? '#059669' : '#DC2626', marginTop: 4 }}>
                    {fmtSignedMoney(st.net_pnl_usd, currency)}
                  </div>
                  <div style={{ fontSize: 11, color: muted }}>{st.trades} trades · {fmt(st.win_rate_pct, 1)}% WR</div>
                </div>
              ))}
            </div>
          </div>

          <div className="chart-container" style={{ padding: 16 }}>
            <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 12, textTransform: 'uppercase', color: muted }}>
              Regime Breakdown
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10 }}>
              {Object.entries(backtest.regime_breakdown).map(([reg, st]) => (
                <div key={reg} style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: '10px 12px' }}>
                  <div style={{ fontSize: 11, fontWeight: 700 }}>{reg}</div>
                  <div style={{ fontSize: 14, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: st.net_pnl_usd >= 0 ? '#059669' : '#DC2626', marginTop: 4 }}>
                    {fmtSignedMoney(st.net_pnl_usd, currency)}
                  </div>
                  <div style={{ fontSize: 11, color: muted }}>{st.trades} trades · {fmt(st.win_rate_pct, 1)}% WR</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* 5-Bucket Stop-Loss Failure Diagnostics & Multi-Asset MCPT Promotion Matrix */}
      {(backtest?.sl_diagnostics || validationSweep || promotions.length > 0) && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(380px, 1fr))', gap: 16 }}>
          {(backtest?.sl_diagnostics || validationSweep?.sl_diagnostics_summary) && (
            <div className="chart-container" style={{ padding: 18 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                <span style={{ fontSize: 13, fontWeight: 700 }}>Stop-Loss Failure Diagnostics (5 Root Causes)</span>
                <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: '#D97706', fontWeight: 700 }}>
                  Dominant: {(validationSweep?.sl_diagnostics_summary ?? backtest?.sl_diagnostics)?.dominant_cause}
                </span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {((validationSweep?.sl_diagnostics_summary ?? backtest?.sl_diagnostics)?.breakdown || []).map((b) => (
                  <div key={b.category} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                      <span>{b.category}</span>
                      <span style={{ color: muted }}>{b.count} ({fmt(b.pct, 1)}%)</span>
                    </div>
                    <div style={{ width: '100%', height: 6, borderRadius: 3, background: surfaceBg, overflow: 'hidden' }}>
                      <div
                        style={{
                          width: `${Math.min(100, b.pct)}%`,
                          height: '100%',
                          background:
                            b.category === 'NORMAL_VARIANCE_SL'
                              ? '#059669'
                              : b.category === 'COUNTER_TREND_FRACTAL_TRAP'
                                ? '#DC2626'
                                : '#D97706',
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {(validationSweep || promotions.length > 0) && (
            <div className="chart-container" style={{ padding: 18 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
                <span style={{ fontSize: 13, fontWeight: 700 }}>
                  MCPT &amp; Walk-Forward Promotion Matrix ({(validationSweep?.results || promotions).length} Pairs)
                </span>
                <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: muted }}>
                  Shadow Log: {shadowCount}
                </span>
              </div>
              <div style={{ overflowX: 'auto', maxHeight: 260, overflowY: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11, textAlign: 'left' }}>
                  <thead>
                    <tr style={{ background: surfaceBg, borderBottom: `1px solid ${border}`, color: muted }}>
                      <th style={{ padding: '7px 8px' }}>Asset</th>
                      <th style={{ padding: '7px 8px' }}>Strategy</th>
                      <th style={{ padding: '7px 8px' }}>Gate</th>
                      <th style={{ padding: '7px 8px' }}>IS PF</th>
                      <th style={{ padding: '7px 8px' }}>OOS PF</th>
                      <th style={{ padding: '7px 8px' }}>IS p</th>
                      <th style={{ padding: '7px 8px' }}>WF p</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(validationSweep?.results || promotions).slice(0, 30).map((row) => (
                      <tr key={`${row.symbol}-${row.strategy_id}`} style={{ borderBottom: `1px solid ${border}` }}>
                        <td style={{ padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700 }}>{row.symbol}</td>
                        <td style={{ padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace' }}>{row.strategy_id}</td>
                        <td style={{ padding: '6px 8px' }}>
                          <span
                            style={{
                              fontSize: 10,
                              fontWeight: 700,
                              fontFamily: 'JetBrains Mono, monospace',
                              color: row.promoted_to_live ? '#059669' : '#D97706',
                              background: row.promoted_to_live ? 'rgba(5,150,105,0.12)' : 'rgba(217,119,6,0.12)',
                              padding: '2px 6px',
                              borderRadius: 4,
                            }}
                          >
                            {row.promoted_to_live ? 'LIVE' : 'RESEARCH'}
                          </span>
                        </td>
                        <td style={{ padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.in_sample_pf, 2)}</td>
                        <td style={{ padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: row.oos_walk_forward_pf >= 1.2 ? '#059669' : muted }}>
                          {fmt(row.oos_walk_forward_pf, 2)}
                        </td>
                        <td style={{ padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.insample_mcpt_p, 3)}</td>
                        <td style={{ padding: '6px 8px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.walk_forward_mcpt_p, 3)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}

      {/* AI Strategy Evolution Leaderboard, Parameter Mutations & 6-Category SL Diagnosis */}
      {evoResult && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: 16 }}>
            <div className="chart-container" style={{ padding: 18 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                <span style={{ fontSize: 13, fontWeight: 700 }}>6-Category SL Root-Cause Diagnosis</span>
                <span style={{ fontSize: 11, fontFamily: 'JetBrains Mono, monospace', color: '#D97706', fontWeight: 700 }}>
                  {evoResult.sl_diagnosis_summary.dominant_cause}
                </span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {evoResult.sl_diagnosis_summary.breakdown.map((b) => (
                  <div key={b.category} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                      <span>{b.category}</span>
                      <span style={{ color: muted }}>{b.count} ({fmt(b.pct, 1)}%)</span>
                    </div>
                    <div style={{ width: '100%', height: 6, borderRadius: 3, background: surfaceBg, overflow: 'hidden' }}>
                      <div style={{ width: `${Math.min(100, b.pct)}%`, height: '100%', background: '#2563EB' }} />
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {evoResult.leaderboard[0] && (
              <div className="chart-container" style={{ padding: 18 }}>
                <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 10 }}>
                  Top Evolution Mutation ({evoResult.leaderboard[0].strategy_id} · {evoResult.leaderboard[0].symbol})
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                  <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: 10 }}>
                    <div style={{ color: muted, fontWeight: 700, marginBottom: 4 }}>BEFORE (BASELINE)</div>
                    <div>PF: {fmt(evoResult.leaderboard[0].before_pf, 2)}</div>
                    <div>min_rr: {String(evoResult.leaderboard[0].before_params?.min_rr ?? '—')}</div>
                    <div>adx: [{String(evoResult.leaderboard[0].before_params?.adx_min ?? '—')}..{String(evoResult.leaderboard[0].before_params?.adx_max ?? '—')}]</div>
                    <div>liq_z: {String(evoResult.leaderboard[0].before_params?.liq_flush_z_min ?? '—')}</div>
                  </div>
                  <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 6, padding: 10 }}>
                    <div style={{ color: '#059669', fontWeight: 700, marginBottom: 4 }}>AFTER (MUTATED)</div>
                    <div>PF: <b>{fmt(evoResult.leaderboard[0].overall_pf, 2)}</b></div>
                    <div>min_rr: {String(evoResult.leaderboard[0].best_params?.min_rr ?? '—')}</div>
                    <div>adx: [{String(evoResult.leaderboard[0].best_params?.adx_min ?? '—')}..{String(evoResult.leaderboard[0].best_params?.adx_max ?? '—')}]</div>
                    <div>liq_z: {String(evoResult.leaderboard[0].best_params?.liq_flush_z_min ?? '—')}</div>
                  </div>
                </div>
              </div>
            )}
          </div>

          <div className="chart-container" style={{ padding: 18 }}>
            <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 10 }}>
              AI Strategy Evolution Leaderboard ({evoResult.leaderboard.length} Agents · Cross-Regime TP Consistency)
            </div>
            <div style={{ overflowX: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11, textAlign: 'left' }}>
                <thead>
                  <tr style={{ background: surfaceBg, borderBottom: `1px solid ${border}`, color: muted }}>
                    <th style={{ padding: '8px 10px' }}>Asset</th>
                    <th style={{ padding: '8px 10px' }}>Agent</th>
                    <th style={{ padding: '8px 10px' }}>Status</th>
                    <th style={{ padding: '8px 10px' }}>Overall PF</th>
                    <th style={{ padding: '8px 10px' }}>Worst Regime PF</th>
                    <th style={{ padding: '8px 10px' }}>Bull / Bear / Chop TP%</th>
                    <th style={{ padding: '8px 10px' }}>OOS PF</th>
                    <th style={{ padding: '8px 10px' }}>WF MCPT p</th>
                    <th style={{ padding: '8px 10px' }}>Dominant SL Cause</th>
                  </tr>
                </thead>
                <tbody>
                  {evoResult.leaderboard.map((row) => {
                    const bull = row.regime_stats?.TRENDING_BULL;
                    const bear = row.regime_stats?.TRENDING_BEAR;
                    const chop = row.regime_stats?.RANGING_CHOP;
                    return (
                      <tr key={`${row.symbol}-${row.strategy_id}`} style={{ borderBottom: `1px solid ${border}` }}>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700 }}>{row.symbol}</td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{row.strategy_id}</td>
                        <td style={{ padding: '7px 10px' }}>
                          <span
                            style={{
                              fontSize: 10,
                              fontWeight: 700,
                              fontFamily: 'JetBrains Mono, monospace',
                              padding: '2px 6px',
                              borderRadius: 4,
                              color: row.promoted_to_live ? '#059669' : '#DC2626',
                              background: row.promoted_to_live ? 'rgba(5,150,105,0.12)' : 'rgba(220,38,38,0.12)',
                            }}
                          >
                            {row.status}
                          </span>
                        </td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700 }}>{fmt(row.overall_pf, 2)}</td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.worst_regime_pf, 2)}</td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace' }}>
                          {bull ? `${fmt(bull.tp_hit_rate, 0)}%` : '—'} / {bear ? `${fmt(bear.tp_hit_rate, 0)}%` : '—'} / {chop ? `${fmt(chop.tp_hit_rate, 0)}%` : '—'}
                        </td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.oos_walk_forward_pf, 2)}</td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.walk_forward_mcpt_p, 3)}</td>
                        <td style={{ padding: '7px 10px', fontFamily: 'JetBrains Mono, monospace', color: '#D97706' }}>{row.dominant_sl_cause}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* Multi-Strategy Comparison Table (Surviving Positive-Expectancy Strategies) */}
      {matrix?.strategy_comparison && matrix.strategy_comparison.length > 0 && (
        <div className="chart-container">
          <div style={{ padding: '14px 20px', borderBottom: `1px solid ${border}`, fontSize: 14, fontWeight: 700 }}>
            {matrix.strategy_comparison.length}-Strategy Side-by-Side Comparison ({symbol} · {resolution} · Candle-Close · 1:2.5 R:R)
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12, textAlign: 'left' }}>
              <thead>
                <tr style={{ background: surfaceBg, borderBottom: `1px solid ${border}`, color: muted, fontSize: 11 }}>
                  <th style={{ padding: '10px 14px' }}>Strategy</th>
                  <th style={{ padding: '10px 14px' }}>Status</th>
                  <th style={{ padding: '10px 14px' }}>Trades</th>
                  <th style={{ padding: '10px 14px' }}>Win Rate</th>
                  <th style={{ padding: '10px 14px' }}>Profit Factor</th>
                  <th style={{ padding: '10px 14px' }}>Net PnL</th>
                  <th style={{ padding: '10px 14px' }}>Max DD</th>
                  <th style={{ padding: '10px 14px' }}>Sharpe</th>
                  <th style={{ padding: '10px 14px' }}>MFE / MAE</th>
                </tr>
              </thead>
              <tbody>
                {matrix.strategy_comparison.map((row) => {
                  const pill = statusPill(row.status);
                  return (
                    <tr
                      key={row.strategy}
                      onClick={() => {
                        const nextStrat = normalizeStrategyKey(row.strategy);
                        setStrategy(nextStrat);
                        runBacktest({ strategy: nextStrat });
                      }}
                      style={{ borderBottom: `1px solid ${border}`, cursor: 'pointer' }}
                    >
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700 }}>{row.strategy}</td>
                      <td style={{ padding: '10px 14px' }}>
                        <span style={{ fontSize: 10, fontWeight: 700, fontFamily: 'JetBrains Mono, monospace', color: pill.color, background: pill.bg, border: `1px solid ${pill.border}`, padding: '3px 8px', borderRadius: 4 }}>
                          {row.status}
                        </span>
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{row.total_trades}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.win_rate_pct, 1)}%</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: pill.color }}>{fmt(row.profit_factor, 2)}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: row.net_pnl_usd >= 0 ? '#059669' : '#DC2626' }}>
                        {fmtSignedMoney(row.net_pnl_usd, currency)}
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', color: '#DC2626' }}>-{fmt(row.max_drawdown_pct, 2)}%</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(row.sharpe_ratio, 2)}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>+{fmt(row.avg_mfe_r, 2)}R / -{fmt(row.avg_mae_r, 2)}R</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Strategy Pruning Matrix */}
      {matrix && (
        <div className="chart-container">
          <div
            style={{
              padding: '14px 20px',
              borderBottom: `1px solid ${border}`,
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 10,
            }}
          >
            <div>
              <span style={{ fontSize: 14, fontWeight: 700 }}>Strategy Pruning Matrix</span>
              <span style={{ fontSize: 12, color: muted, marginLeft: 10 }}>
                Click any row to load parameters
              </span>
            </div>
            <div style={{ display: 'flex', gap: 8, fontFamily: 'JetBrains Mono, monospace', fontSize: 11, fontWeight: 700 }}>
              <span style={{ color: '#059669', background: 'rgba(5,150,105,0.12)', padding: '4px 10px', borderRadius: 6 }}>
                KEEP: {matrix.counts.KEEP}
              </span>
              <span style={{ color: '#D97706', background: 'rgba(217,119,6,0.12)', padding: '4px 10px', borderRadius: 6 }}>
                WATCH: {matrix.counts.WATCH}
              </span>
              <span style={{ color: '#DC2626', background: 'rgba(220,38,38,0.12)', padding: '4px 10px', borderRadius: 6 }}>
                DROP: {matrix.counts.DROP}
              </span>
            </div>
          </div>

          <div style={{ overflowX: 'auto', maxHeight: 360 }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12, textAlign: 'left' }}>
              <thead>
                <tr style={{ background: surfaceBg, borderBottom: `1px solid ${border}`, color: muted, fontSize: 11 }}>
                  <th style={{ padding: '10px 14px' }}>ID</th>
                  <th style={{ padding: '10px 14px' }}>Strategy</th>
                  <th style={{ padding: '10px 14px' }}>Status</th>
                  <th style={{ padding: '10px 14px' }}>Survival Gate</th>
                  <th style={{ padding: '10px 14px' }}>SL Mode</th>
                  <th style={{ padding: '10px 14px' }}>ATR</th>
                  <th style={{ padding: '10px 14px' }}>R:R</th>
                  <th style={{ padding: '10px 14px' }}>ADX≥</th>
                  <th style={{ padding: '10px 14px' }}>Trades</th>
                  <th style={{ padding: '10px 14px' }}>Win Rate</th>
                  <th style={{ padding: '10px 14px' }}>PF</th>
                  <th style={{ padding: '10px 14px' }}>Net PnL</th>
                  <th style={{ padding: '10px 14px' }}>Max DD</th>
                  <th style={{ padding: '10px 14px' }}>Sharpe</th>
                </tr>
              </thead>
              <tbody>
                {matrix.variants.map((v) => {
                  const pill = statusPill(v.status);
                  return (
                    <tr
                      key={v.variant_id}
                      onClick={() => loadVariant(v)}
                      style={{
                        borderBottom: `1px solid ${border}`,
                        cursor: 'pointer',
                      }}
                    >
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 600 }}>
                        {v.variant_id}
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>
                        {v.strategy || strategy}
                      </td>
                      <td style={{ padding: '10px 14px' }}>
                        <span
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            fontFamily: 'JetBrains Mono, monospace',
                            color: pill.color,
                            background: pill.bg,
                            border: `1px solid ${pill.border}`,
                            padding: '3px 8px',
                            borderRadius: 4,
                          }}
                        >
                          {v.status}
                        </span>
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>
                        <span
                          title={v.survival_reasons?.join(' · ') || 'Passed Survival Gate'}
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            padding: '2px 7px',
                            borderRadius: 4,
                            color: v.survival_passed ? '#26A69A' : '#EF5350',
                            background: v.survival_passed ? 'rgba(38,166,154,0.12)' : 'rgba(239,83,80,0.12)',
                          }}
                        >
                          {v.survival_passed ? 'PASS' : 'EXCLUDED'}
                        </span>
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{v.sl_mode}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{v.atr_sl_mult}x</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>1:{v.rr_ratio}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{v.adx_min}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{v.total_trades}</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(v.win_rate_pct, 1)}%</td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', fontWeight: 700, color: pill.color }}>
                        {fmt(v.profit_factor, 2)}
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', color: v.net_pnl_usd >= 0 ? '#059669' : '#DC2626', fontWeight: 600 }}>
                        {fmtSignedMoney(v.net_pnl_usd, currency)}
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace', color: '#DC2626' }}>
                        -{fmt(v.max_drawdown_pct, 2)}%
                      </td>
                      <td style={{ padding: '10px 14px', fontFamily: 'JetBrains Mono, monospace' }}>{fmt(v.sharpe_ratio, 2)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Itemized Trade Log with MFE/MAE */}
      {backtest && (
        <div className="chart-container">
          <div style={{ padding: '14px 20px', borderBottom: `1px solid ${border}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div>
              <span style={{ fontSize: 14, fontWeight: 700 }}>Simulated Trade Log (MFE / MAE)</span>
              <span style={{ fontSize: 11, color: muted, marginLeft: 10 }}>Click any trade row for full dossier breakdown</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <span style={{ fontSize: 12, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
                {backtest.trades.length} closed trades
              </span>
              <button
                onClick={() => {
                  setDossierTradeId(backtest.trades[0]?.trade_id ?? null);
                  setDossierOpen(true);
                }}
                disabled={backtest.trades.length === 0}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  background: dark ? '#F3F4F6' : '#0A0A0A',
                  color: dark ? '#0B0E14' : '#FFFFFF',
                  border: 'none',
                  borderRadius: 6,
                  padding: '6px 12px',
                  fontSize: 11,
                  fontWeight: 700,
                  cursor: backtest.trades.length === 0 ? 'not-allowed' : 'pointer',
                  opacity: backtest.trades.length === 0 ? 0.5 : 1,
                }}
              >
                <FileSpreadsheet size={13} strokeWidth={1.75} /> View Full Backtest Breakdown
              </button>
            </div>
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12, textAlign: 'left' }}>
              <thead>
                <tr style={{ background: surfaceBg, borderBottom: `1px solid ${border}`, color: muted, fontSize: 11 }}>
                  <th style={{ padding: '10px 12px' }}>#</th>
                  <th style={{ padding: '10px 12px' }}>Entry (IST)</th>
                  <th style={{ padding: '10px 12px' }}>Side</th>
                  <th style={{ padding: '10px 12px' }}>Qty</th>
                  <th style={{ padding: '10px 12px' }}>Entry</th>
                  <th style={{ padding: '10px 12px' }}>Exit</th>
                  <th style={{ padding: '10px 12px' }}>Net PnL</th>
                  <th style={{ padding: '10px 12px' }}>R</th>
                  <th style={{ padding: '10px 12px' }}>MFE (R)</th>
                  <th style={{ padding: '10px 12px' }}>MAE (R)</th>
                  <th style={{ padding: '10px 12px' }}>Exit Reason</th>
                  <th style={{ padding: '10px 12px' }}>Session</th>
                </tr>
              </thead>
              <tbody>
                {backtest.trades.length === 0 ? (
                  <tr>
                    <td colSpan={12} style={{ padding: 24, textAlign: 'center', color: muted }}>
                      No trades simulated with current parameters.
                    </td>
                  </tr>
                ) : (
                  backtest.trades.map((t) => (
                    <tr
                      key={t.trade_id}
                      className="qh-row-clickable"
                      onClick={() => {
                        setDossierTradeId(t.trade_id);
                        setDossierOpen(true);
                      }}
                      style={{ borderBottom: `1px solid ${border}` }}
                    >
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', color: muted }}>{t.trade_id}</td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap' }}>{fmtIST(t.entry_time)}</td>
                      <td style={{ padding: '10px 12px' }}>
                        <span
                          style={{
                            fontSize: 10,
                            fontWeight: 700,
                            fontFamily: 'JetBrains Mono, monospace',
                            padding: '2px 7px',
                            borderRadius: 4,
                            color: t.side === 'LONG' ? '#059669' : '#DC2626',
                            background: t.side === 'LONG' ? 'rgba(5,150,105,0.1)' : 'rgba(220,38,38,0.1)',
                          }}
                        >
                          {t.side}
                        </span>
                      </td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace' }}>{t.contracts}</td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace' }}>${fmt(t.entry_price)}</td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace' }}>${fmt(t.exit_price)}</td>
                      <td
                        style={{
                          padding: '10px 12px',
                          fontFamily: 'JetBrains Mono, monospace',
                          fontWeight: 700,
                          color: t.net_pnl >= 0 ? '#059669' : '#DC2626',
                        }}
                      >
                        {fmtSignedMoney(t.net_pnl, currency)}
                      </td>
                      <td
                        style={{
                          padding: '10px 12px',
                          fontFamily: 'JetBrains Mono, monospace',
                          color: t.r_multiple >= 0 ? '#059669' : '#DC2626',
                        }}
                      >
                        {t.r_multiple >= 0 ? '+' : ''}{fmt(t.r_multiple, 2)}R
                      </td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', color: '#059669' }}>
                        +{fmt(t.mfe_r, 2)}R
                      </td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', color: '#DC2626' }}>
                        -{fmt(t.mae_r, 2)}R
                      </td>
                      <td style={{ padding: '10px 12px' }}>
                        <ExitReasonBadge reason={t.exit_reason} ink={ink} />
                      </td>
                      <td style={{ padding: '10px 12px', fontFamily: 'JetBrains Mono, monospace', fontSize: 11, color: muted }}>{t.session}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {backtest && (
        <TradeDossierModal
          open={dossierOpen}
          trades={backtest.trades}
          initialTradeId={dossierTradeId}
          symbol={symbol}
          resolution={resolution}
          defaultStrategy={backtest.strategy || strategy}
          initialCapital={capitalUsd >= 1 ? capitalUsd : 10000}
          currency={currency}
          dark={dark}
          onClose={() => setDossierOpen(false)}
        />
      )}
    </div>
  );
}
