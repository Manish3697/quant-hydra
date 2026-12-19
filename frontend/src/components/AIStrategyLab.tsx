'use client';

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Award,
  CheckCircle2,
  Cpu,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import { fetchWithTimeout } from '../lib/delta';
import {
  AIAgentCatalogItem,
  AIAgentReport,
  AILabApplyUpgradeResponse,
  AILabDiagnosticsJobStartResponse,
  AILabDiagnosticsJobStatusResponse,
  AILabRunResponse,
  MCPTDistributionBlock,
  MCPTValidationResponse,
  SymbolCode,
} from '../types/trading';

interface AIStrategyLabProps {
  defaultSymbol: SymbolCode;
  defaultResolution: string;
  dark: boolean;
  onUpgradeApplied?: (symbol: SymbolCode, strategyId: string, newVersion: number) => void;
}

const ASSET_OPTIONS: { value: string; label: string }[] = [
  { value: 'ETHUSD', label: 'ETHUSD (Ethereum Perp)' },
  { value: 'BTCUSD', label: 'BTCUSD (Bitcoin Perp)' },
  { value: 'XAUTUSD', label: 'XAUUSD / XAUTUSD (Gold)' },
  { value: 'SOLUSD', label: 'SOLUSD (Solana Perp)' },
  { value: 'ZECUSD', label: 'ZECUSD (Zcash Perp)' },
];

const TF_OPTIONS = ['1m', '5m', '15m', '1h', '4h'] as const;
const LOOKBACK_OPTIONS = [
  { value: 30, label: '30 Days' },
  { value: 90, label: '90 Days (3M)' },
  { value: 180, label: '180 Days (6M)' },
] as const;

const FALLBACK_AGENT_OPTIONS: ReadonlyArray<{ strategy_id: string; name: string }> = [
  { strategy_id: 'rp-strategy', name: 'RP & ORB Sweep' },
  { strategy_id: 'qhs-strategy', name: 'QHS Strategy' },
  { strategy_id: 'brad-goh-market-structure', name: 'Brad Goh Structure' },
  { strategy_id: 'tori-trendlines', name: 'Tori Trendlines' },
  { strategy_id: 'validated-sd', name: 'Validated S/D' },
  { strategy_id: 'liquidity-targeting', name: 'Liquidity Targeting' },
  { strategy_id: 'session-orb', name: 'Session Displacement ORB' },
  { strategy_id: 'wyckoff-cycle', name: 'Wyckoff Cycle' },
  { strategy_id: 'donchian-breakout', name: 'Donchian Breakout' },
  { strategy_id: 'trend-join', name: 'Trend Join' },
  { strategy_id: 'retracement_finder', name: 'Retracement Finder' },
];

function normalizeAgentId(raw?: string | null): string {
  const val = (raw || '').trim();
  if (!val) return 'all';
  const low = val.toLowerCase();
  if (low === 'all' || low.startsWith('all strategy')) return 'all';
  if (low === 'qhs-strategy' || low === 'qhs_strategy' || low === 'qhs' || low.startsWith('qhs strategy')) {
    return 'qhs-strategy';
  }
  if (low === 'rp-strategy' || low === 'rp_strategy' || low === 'rp' || low.startsWith('rp & orb') || low.startsWith('rp strategy')) {
    return 'rp-strategy';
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
      return `${context} wait window elapsed while polling backend status. Click Retry or Force Refresh.`;
    }
    if (/failed to fetch|networkerror|load failed|network request failed|fetch failed|econnrefused|err_connection/i.test(msg)) {
      return `${context}: Network request dropped via /api proxy. Click Retry to verify /api/health.`;
    }
    if (msg.trim()) return msg;
  }
  return `${context} failed unexpectedly. Click Retry to verify /api/health and run again.`;
}

async function resolveErrorWithHealthCheck(
  err: unknown,
  context: string,
  progressNote?: string
): Promise<string> {
  const rawMsg = err instanceof Error ? err.message.trim() : '';
  const isNetworkOrTimeout =
    (err instanceof Error && (err.name === 'AbortError' || /timed out|timeout|aborted|failed to fetch|networkerror|load failed|network request failed|fetch failed|econnrefused|err_connection/i.test(rawMsg))) ||
    !rawMsg;

  if (!isNetworkOrTimeout) {
    return rawMsg;
  }

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 3000);
  try {
    const healthRes = await fetch('/api/health', { cache: 'no-store', signal: ctrl.signal });
    if (!healthRes.ok) {
      const detail = await readApiError(healthRes, 'Backend health check (/api/health)');
      return `${context}: ${detail}. Verify uvicorn is running on port 8000 and click Retry.`;
    }
    const statusSuffix = progressNote ? ` (${progressNote})` : '';
    return `${context}: Backend /api/health is OK${statusSuffix} — ${rawMsg || 'request interrupted or still processing'}. Click Retry.`;
  } catch {
    return `${context}: Backend /api/health unreachable. Verify uvicorn is running on port 8000 and click Retry.`;
  } finally {
    clearTimeout(timer);
  }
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

function humanSLCause(code: string): string {
  switch (code) {
    case 'SL_TOO_TIGHT':
      return 'SL Too Tight (<0.35 ATR wick)';
    case 'COUNTER_TREND_FIGHT':
      return 'Counter-Trend Fight (4H/1H)';
    case 'ASIAN_CHOP_TRAP':
      return 'Asian Chop Trap (<14:00 IST)';
    case 'CHASING_EXTENDED_MOVE':
      return 'Chasing Extended Move (>1.5 ATR)';
    case 'OVEREXTENDED_TP':
      return 'Overextended TP (Gave back >=2.5R)';
    case 'NEWS_VOLATILITY_SPIKE':
      return 'News Volatility Spike';
    case 'SWEPT_AT_ROUND_NUMBER':
      return 'Swept at Round Number / $$$ SL';
    case 'ENTERED_BEFORE_INDUCEMENT_SWEEP':
      return 'Entered Before Inducement Sweep';
    case 'FUNDING_SQUEEZE_TRAP':
      return 'Funding & OI Squeeze Trap';
    default:
      return code || 'None';
  }
}

export default function AIStrategyLab({
  defaultSymbol,
  defaultResolution,
  dark,
  onUpgradeApplied,
}: AIStrategyLabProps) {
  const [symbol, setSymbol] = useState<string>(defaultSymbol || 'ETHUSD');
  const [resolution, setResolution] = useState<string>(
    TF_OPTIONS.includes(defaultResolution as (typeof TF_OPTIONS)[number]) ? defaultResolution : '15m'
  );
  const [lookbackDays, setLookbackDays] = useState<number>(180);
  const [selectedScope, setSelectedScope] = useState<string>('all');

  const [catalog, setCatalog] = useState<AIAgentCatalogItem[]>([]);
  const [runData, setRunData] = useState<AILabRunResponse | null>(null);
  const [focusedStrategyId, setFocusedStrategyId] = useState<string>('rp-strategy');
  const [running, setRunning] = useState<boolean>(false);
  const [diagProgress, setDiagProgress] = useState<{
    jobId: string;
    completed: number;
    total: number;
    currentAgentName: string;
    percent: number;
    cached?: boolean;
  } | null>(null);
  const diagRunSeqRef = useRef<number>(0);
  const diagPollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [upgradingId, setUpgradingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<boolean>(false);
  const lastFailedActionRef = useRef<(() => Promise<void>) | null>(null);
  const [upgradeBanner, setUpgradeBanner] = useState<AILabApplyUpgradeResponse | null>(null);
  const [tradeFilter, setTradeFilter] = useState<'ALL' | 'WIN' | 'LOSS'>('ALL');
  const [mcptData, setMcptData] = useState<MCPTValidationResponse | null>(null);
  const [mcptLoading, setMcptLoading] = useState<boolean>(false);
  const [mcptError, setMcptError] = useState<string | null>(null);
  const [mcptRetrying, setMcptRetrying] = useState<boolean>(false);

  const panelBg = dark ? '#131722' : '#FFFFFF';
  const surfaceBg = dark ? '#1A1F2E' : '#F8FAFC';
  const border = dark ? '#2A2E39' : '#E5E7EB';
  const ink = dark ? '#F3F4F6' : '#0A0A0A';
  const muted = dark ? '#9CA3AF' : '#6B7280';

  const fetchAgents = useCallback(async (sym: string) => {
    try {
      const res = await fetchWithTimeout(`/api/ai-lab/agents?symbol=${encodeURIComponent(sym)}`, {}, 5000);
      if (res.ok) {
        const json = await res.json();
        if (Array.isArray(json.agents)) {
          setCatalog(json.agents);
        }
      }
    } catch {
      // ignore offline prefetch failure
    }
  }, []);

  const runDiagnostics = useCallback(
    async (scopeOverride?: string, forceRefresh = false) => {
      const runSeq = ++diagRunSeqRef.current;
      if (diagPollTimerRef.current) {
        clearTimeout(diagPollTimerRef.current);
        diagPollTimerRef.current = null;
      }

      setRunning(true);
      setError(null);
      const targetScope = normalizeAgentId(scopeOverride ?? selectedScope);
      const estimatedTotal = targetScope === 'all' ? (catalog.length || FALLBACK_AGENT_OPTIONS.length) : 1;
      let latestProgressNote = 'initializing job';
      setDiagProgress({
        jobId: '',
        completed: 0,
        total: estimatedTotal,
        currentAgentName: 'Initializing diagnostics…',
        percent: 0,
      });

      try {
        const startRes = await fetchWithTimeout(
          '/api/strategy-lab/diagnostics/start',
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              strategy_id: targetScope,
              symbol,
              resolution,
              lookback_days: lookbackDays,
              force_refresh: forceRefresh,
            }),
          },
          8000
        );
        if (!startRes.ok) {
          throw new Error(await readApiError(startRes, 'AI Strategy Lab diagnostics start'));
        }
        const startJson: AILabDiagnosticsJobStartResponse = await startRes.json();
        if (diagRunSeqRef.current !== runSeq) return;

        setDiagProgress({
          jobId: startJson.job_id,
          completed: 0,
          total: startJson.total_agents || estimatedTotal,
          currentAgentName: 'Precomputing shared features…',
          percent: 0,
        });

        while (diagRunSeqRef.current === runSeq) {
          const statusRes = await fetchWithTimeout(
            `/api/strategy-lab/diagnostics/status/${encodeURIComponent(startJson.job_id)}`,
            { cache: 'no-store' },
            15000
          );
          if (!statusRes.ok) {
            throw new Error(await readApiError(statusRes, 'Diagnostics status poll'));
          }
          const statusJson: AILabDiagnosticsJobStatusResponse = await statusRes.json();
          if (diagRunSeqRef.current !== runSeq) return;

          latestProgressNote = `Agent ${statusJson.completed_agents}/${statusJson.total_agents}: ${statusJson.current_agent_name}`;
          setDiagProgress({
            jobId: statusJson.job_id,
            completed: statusJson.completed_agents,
            total: statusJson.total_agents,
            currentAgentName: statusJson.current_agent_name,
            percent: statusJson.percent,
            cached: statusJson.cached,
          });

          const progressiveReports =
            statusJson.result?.reports ??
            (Array.isArray(statusJson.reports) && statusJson.reports.length > 0
              ? statusJson.reports
              : statusJson.partial_reports);

          if (Array.isArray(progressiveReports) && progressiveReports.length > 0) {
            const payload: AILabRunResponse = statusJson.result ?? {
              symbol: statusJson.symbol,
              resolution: statusJson.resolution,
              lookback_days: statusJson.lookback_days,
              symbols_scanned: [statusJson.symbol],
              resolutions_scanned: [statusJson.resolution],
              reports: progressiveReports,
              generated_at: Math.floor(Date.now() / 1000),
              cached: statusJson.cached,
            };
            setRunData(payload);

            if (targetScope !== 'all') {
              const matched = payload.reports.find((r) => r.strategy_id === targetScope);
              if (matched) setFocusedStrategyId(matched.strategy_id);
            } else {
              setFocusedStrategyId((prev) =>
                payload.reports.some((r) => r.strategy_id === prev) ? prev : payload.reports[0].strategy_id
              );
            }
          }

          if (statusJson.status === 'completed') {
            fetchAgents(symbol);
            break;
          }
          if (statusJson.status === 'failed') {
            throw new Error(statusJson.error || 'AI Strategy Lab diagnostics job failed.');
          }

          await new Promise<void>((resolve) => {
            diagPollTimerRef.current = setTimeout(() => {
              diagPollTimerRef.current = null;
              resolve();
            }, 500);
          });
        }
      } catch (err) {
        if (diagRunSeqRef.current === runSeq) {
          lastFailedActionRef.current = () => runDiagnostics(scopeOverride, forceRefresh);
          const resolvedMsg = await resolveErrorWithHealthCheck(
            err,
            'AI Strategy Lab diagnostics',
            latestProgressNote
          );
          if (diagRunSeqRef.current === runSeq) {
            setError(resolvedMsg);
          }
        }
      } finally {
        if (diagRunSeqRef.current === runSeq) {
          setRunning(false);
          setDiagProgress(null);
        }
      }
    },
    [symbol, resolution, lookbackDays, selectedScope, catalog.length, fetchAgents]
  );

  useEffect(() => {
    return () => {
      diagRunSeqRef.current += 1;
      if (diagPollTimerRef.current) {
        clearTimeout(diagPollTimerRef.current);
        diagPollTimerRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    fetchAgents(symbol);
  }, [symbol, fetchAgents]);

  // Auto-run diagnostic on first mount so tab opens populated with concrete metrics
  useEffect(() => {
    runDiagnostics('all');
    fetchWithTimeout('/api/ai-lab/tournament/latest', {}, 6000)
      .then((res) => (res.ok ? res.json() : null))
      .then((json) => {
        if (json && Array.isArray(json.leaderboard) && json.leaderboard.length > 0) {
          setTournamentData(json);
        }
      })
      .catch(() => {
        /* ignore if no tournament cached yet */
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const [rulesDraft, setRulesDraft] = useState<Record<string, number | boolean | string>>({});
  const [filtersDraft, setFiltersDraft] = useState<Record<string, number | boolean | string>>({});
  const [slTpDraft, setSlTpDraft] = useState<Record<string, number | boolean | string>>({});
  const [configMsg, setConfigMsg] = useState<string | null>(null);
  const [harnessMode, setHarnessMode] = useState<'sequential' | 'parallel'>('parallel');
  const [harnessBusy, setHarnessBusy] = useState(false);
  const [harnessResult, setHarnessResult] = useState<{
    strategy_id: string;
    symbol: string;
    mode: string;
    k_branches: number;
    composed: boolean;
    version: number;
    min_pf_gain_required: number;
    max_mc_dd_pct: number;
    rejection_reason?: string | null;
    baseline_oos: { oos_pf: number; oos_sharpe: number; oos_win_rate_pct: number; oos_trades: number; mc_p95_max_dd_pct: number };
    winner: { label: string; oos_pf: number; oos_sharpe: number; delta_pf: number; mc_p95_max_dd_pct: number; passes_compose_gate: boolean };
    candidates: { label: string; oos_pf: number; oos_sharpe: number; delta_pf: number; oos_trades: number; mc_p95_max_dd_pct: number; passes_compose_gate: boolean }[];
  } | null>(null);
  const [tournamentBusy, setTournamentBusy] = useState(false);
  const [tournamentData, setTournamentData] = useState<{
    resolution: string;
    lookback_days: number;
    symbols: string[];
    promoted_top3: {
      display_symbol: string;
      symbol: string;
      strategy_id: string;
      name: string;
      best_regime: string;
      oos_pf: number;
      oos_sharpe: number;
      oos_win_rate_pct: number;
      oos_net_pnl_usd: number;
      oos_trades: number;
      mc_p95_max_dd_pct: number;
      tournament_score: number;
      promoted: boolean;
    }[];
    leaderboard: {
      display_symbol: string;
      symbol: string;
      strategy_id: string;
      name: string;
      best_regime: string;
      oos_pf: number;
      oos_sharpe: number;
      oos_win_rate_pct: number;
      oos_net_pnl_usd: number;
      oos_trades: number;
      mc_p95_max_dd_pct: number;
      tournament_score: number;
      promoted: boolean;
    }[];
  } | null>(null);

  const focusedCatalogItem = useMemo(
    () => catalog.find((c) => c.strategy_id === focusedStrategyId) || null,
    [catalog, focusedStrategyId]
  );

  useEffect(() => {
    if (!focusedCatalogItem) return;
    setRulesDraft({ ...(focusedCatalogItem.rules_config || {}) });
    setFiltersDraft({ ...(focusedCatalogItem.filter_guardrails || {}) });
    setSlTpDraft({ ...(focusedCatalogItem.sl_tp_policy || {}) });
    setConfigMsg(null);
  }, [focusedCatalogItem]);

  const runMcptCheck = useCallback(
    async (stratOverride?: string) => {
      const targetId = normalizeAgentId(stratOverride || focusedStrategyId);
      if (!targetId || targetId === 'all') return;
      setMcptLoading(true);
      setMcptError(null);
      try {
        const res = await fetchWithTimeout(
          '/api/ai-lab/mcpt',
          {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              strategy_id: targetId,
              symbol,
              resolution,
              lookback_days: Math.min(90, lookbackDays),
              n_insample_perms: 200,
              n_wf_perms: 100,
              train_ratio: 0.65,
              entry_mode: String(filtersDraft.entry_mode || 'aggressive'),
            }),
          },
          60000
        );
        if (!res.ok) {
          throw new Error(await readApiError(res, 'MCPT validation'));
        }
        const json: MCPTValidationResponse = await res.json();
        setMcptData(json);
      } catch (err) {
        setMcptError(formatRequestError(err, 'MCPT validation'));
      } finally {
        setMcptLoading(false);
      }
    },
    [focusedStrategyId, symbol, resolution, lookbackDays, filtersDraft.entry_mode]
  );

  useEffect(() => {
    if (!focusedStrategyId || !runData) return;
    runMcptCheck(focusedStrategyId);
  }, [focusedStrategyId, symbol, resolution, runData, runMcptCheck]);

  const handleSaveHarnessConfig = async () => {
    if (!focusedCatalogItem) return;
    setHarnessBusy(true);
    setConfigMsg(null);
    setError(null);
    try {
      const res = await fetchWithTimeout(
        `/api/ai-lab/agents/${encodeURIComponent(focusedCatalogItem.strategy_id)}/config`,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            symbol,
            rules_config: rulesDraft,
            filter_guardrails: filtersDraft,
            sl_tp_policy: slTpDraft,
          }),
        },
        15000
      );
      if (!res.ok) {
        throw new Error(await readApiError(res, 'Save Harness config'));
      }
      const json = await res.json();
      setConfigMsg(`Saved v${json.version} modular rules/filters/SL-TP config.`);
      await fetchAgents(symbol);
    } catch (err) {
      lastFailedActionRef.current = handleSaveHarnessConfig;
      setError(formatRequestError(err, 'Save Harness config'));
    } finally {
      setHarnessBusy(false);
    }
  };

  const handleRunHarness2 = async (mode: 'sequential' | 'parallel') => {
    const stratId = focusedCatalogItem?.strategy_id || focusedReport?.strategy_id;
    if (!stratId) return;
    setHarnessMode(mode);
    setHarnessBusy(true);
    setError(null);
    try {
      const res = await fetchWithTimeout(
        '/api/ai-lab/harness2',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            strategy_id: stratId,
            symbol,
            resolution,
            lookback_days: 60,
            mode,
            k_branches: mode === 'parallel' ? 3 : 1,
            min_pf_gain: 0.1,
            max_mc_dd_pct: 25.0,
          }),
        },
        45000
      );
      if (!res.ok) {
        throw new Error(await readApiError(res, 'Harness² optimization'));
      }
      const json = await res.json();
      setHarnessResult(json);
      if (json.composed && onUpgradeApplied) {
        onUpgradeApplied(symbol as SymbolCode, stratId, json.version);
      }
      await fetchAgents(symbol);
    } catch (err) {
      lastFailedActionRef.current = () => handleRunHarness2(mode);
      setError(formatRequestError(err, 'Harness² optimization'));
    } finally {
      setHarnessBusy(false);
    }
  };

  const handleRunTournament = async () => {
    setTournamentBusy(true);
    setError(null);
    try {
      const res = await fetchWithTimeout(
        '/api/ai-lab/tournament',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            symbols: ['ETHUSD', 'BTCUSD', 'XAUUSD', 'SOLUSD', 'ZECUSD'],
            resolution,
            lookback_days: 60,
            top_k_promote: 3,
          }),
        },
        60000
      );
      if (!res.ok) {
        throw new Error(await readApiError(res, 'Overnight Tournament'));
      }
      const json = await res.json();
      setTournamentData(json);
    } catch (err) {
      lastFailedActionRef.current = handleRunTournament;
      setError(formatRequestError(err, 'Overnight Tournament'));
    } finally {
      setTournamentBusy(false);
    }
  };

  const focusedReport: AIAgentReport | null = useMemo(() => {
    if (!runData || runData.reports.length === 0) return null;
    return runData.reports.find((r) => r.strategy_id === focusedStrategyId) || runData.reports[0];
  }, [runData, focusedStrategyId]);

  const handleApplyUpgrade = async (report: AIAgentReport) => {
    setUpgradingId(report.strategy_id);
    setError(null);
    try {
      const res = await fetchWithTimeout(
        '/api/ai-lab/apply-upgrade',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            strategy_id: report.strategy_id,
            symbol: report.symbol,
            resolution: report.resolution,
            lookback_days: lookbackDays,
            override_params: report.recommended_params,
          }),
        },
        30000
      );
      if (!res.ok) {
        throw new Error(await readApiError(res, 'Strategy upgrade'));
      }
      const upgraded: AILabApplyUpgradeResponse = await res.json();
      setUpgradeBanner(upgraded);
      if (onUpgradeApplied) {
        onUpgradeApplied(upgraded.symbol as SymbolCode, upgraded.strategy_id, upgraded.version);
      }
      await runDiagnostics();
    } catch (err) {
      lastFailedActionRef.current = () => handleApplyUpgrade(report);
      setError(formatRequestError(err, 'Strategy upgrade'));
    } finally {
      setUpgradingId(null);
    }
  };

  const verifyBackendHealth = async (): Promise<{ ok: boolean; error?: string }> => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 3000);
    try {
      const healthRes = await fetch('/api/health', { cache: 'no-store', signal: ctrl.signal });
      if (!healthRes.ok) {
        return {
          ok: false,
          error: `${await readApiError(healthRes, 'Backend health check (/api/health)')}. Verify uvicorn is running on port 8000 and click Retry.`,
        };
      }
      return { ok: true };
    } catch {
      return {
        ok: false,
        error: 'Backend health check (/api/health) failed. Verify uvicorn is running on port 8000 and click Retry.',
      };
    } finally {
      clearTimeout(timer);
    }
  };

  const handleRetry = useCallback(async () => {
    setRetrying(true);
    try {
      const health = await verifyBackendHealth();
      if (!health.ok) {
        setError(health.error || 'Backend health check (/api/health) failed.');
        return;
      }
      setError(null);
      if (catalog.length === 0) {
        await fetchAgents(symbol);
      }
      const retryFn = lastFailedActionRef.current ?? (() => runDiagnostics());
      await retryFn();
    } finally {
      setRetrying(false);
    }
  }, [catalog.length, fetchAgents, runDiagnostics, symbol]);

  const handleRetryMcpt = useCallback(async () => {
    setMcptRetrying(true);
    try {
      const health = await verifyBackendHealth();
      if (!health.ok) {
        setMcptError(health.error || 'Backend health check (/api/health) failed.');
        return;
      }
      setMcptError(null);
      await runMcptCheck();
    } finally {
      setMcptRetrying(false);
    }
  }, [runMcptCheck]);

  const dropdownAgents = useMemo(
    () =>
      catalog.length > 0
        ? catalog.map((c) => ({ strategy_id: c.strategy_id, label: `${c.name} (v${c.active_version})` }))
        : FALLBACK_AGENT_OPTIONS.map((a) => ({ strategy_id: a.strategy_id, label: a.name })),
    [catalog]
  );

  const filteredTrades = useMemo(() => {
    if (!focusedReport) return [];
    if (tradeFilter === 'ALL') return focusedReport.trades;
    return focusedReport.trades.filter((t) => t.outcome === tradeFilter);
  }, [focusedReport, tradeFilter]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {/* Header Control Studio */}
      <div
        style={{
          background: panelBg,
          border: `1px solid ${border}`,
          borderRadius: 10,
          padding: 16,
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 14,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <div
            style={{
              width: 38,
              height: 38,
              borderRadius: 9,
              background: 'rgba(41, 98, 255, 0.14)',
              border: '1px solid rgba(41, 98, 255, 0.4)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: '#3B82F6',
            }}
          >
            <Cpu size={19} />
          </div>
          <div>
            <div style={{ fontSize: 15, fontWeight: 800, color: ink, display: 'flex', alignItems: 'center', gap: 8 }}>
              <span>AI Strategy Lab · Adaptive Multi-Regime Autopsy</span>
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 700,
                  padding: '2px 7px',
                  borderRadius: 99,
                  background: 'rgba(38,166,154,0.16)',
                  color: '#26A69A',
                  border: '1px solid rgba(38,166,154,0.35)',
                }}
              >
                {catalog.length || FALLBACK_AGENT_OPTIONS.length} Autonomous Agents
              </span>
              {runData?.cached && (
                <span
                  data-testid="ai-lab-cached-badge"
                  title="Loaded from 15-minute SQLite diagnostics cache"
                  style={{
                    fontSize: 10,
                    fontWeight: 700,
                    padding: '2px 7px',
                    borderRadius: 99,
                    background: 'rgba(59,130,246,0.14)',
                    color: '#60A5FA',
                    border: '1px solid rgba(59,130,246,0.35)',
                  }}
                >
                  Cached (15m TTL)
                </span>
              )}
            </div>
            <div style={{ fontSize: 11.5, color: muted, marginTop: 2 }}>
              Per-strategy TP/SL forensic diagnosis, 5-regime segmentation, OOS verification &amp; 1-click versioned parameter upgrades (v1 → v2 → v3)
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, fontFamily: 'JetBrains Mono, monospace' }}>
          <select
            value={selectedScope}
            onChange={(e) => {
              const next = e.target.value;
              setSelectedScope(next);
              if (next !== 'all' && runData?.reports.some((r) => r.strategy_id === next)) {
                setFocusedStrategyId(next);
              }
            }}
            aria-label="Select AI Strategy Agent"
            style={{
              background: surfaceBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 6,
              padding: '7px 10px',
              fontSize: 11.5,
              fontWeight: 600,
            }}
          >
            <option value="all">All Strategy Agents ({catalog.length || FALLBACK_AGENT_OPTIONS.length})</option>
            {dropdownAgents.map((c) => (
              <option key={c.strategy_id} value={c.strategy_id}>
                {c.label}
              </option>
            ))}
          </select>

          <select
            value={symbol}
            onChange={(e) => setSymbol(e.target.value)}
            aria-label="Select Asset"
            style={{
              background: surfaceBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 6,
              padding: '7px 10px',
              fontSize: 11.5,
              fontWeight: 700,
            }}
          >
            {ASSET_OPTIONS.map((a) => (
              <option key={a.value} value={a.value}>
                {a.label}
              </option>
            ))}
          </select>

          <select
            value={resolution}
            onChange={(e) => setResolution(e.target.value)}
            aria-label="Select Timeframe"
            style={{
              background: surfaceBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 6,
              padding: '7px 10px',
              fontSize: 11.5,
              fontWeight: 700,
            }}
          >
            {TF_OPTIONS.map((tf) => (
              <option key={tf} value={tf}>
                {tf.toUpperCase()}
              </option>
            ))}
          </select>

          <select
            value={lookbackDays}
            onChange={(e) => setLookbackDays(Number(e.target.value))}
            aria-label="Select Lookback"
            style={{
              background: surfaceBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 6,
              padding: '7px 10px',
              fontSize: 11.5,
              fontWeight: 600,
            }}
          >
            {LOOKBACK_OPTIONS.map((lb) => (
              <option key={lb.value} value={lb.value}>
                {lb.label}
              </option>
            ))}
          </select>

          <button
            type="button"
            data-testid="ai-lab-run-btn"
            onClick={() => runDiagnostics()}
            disabled={running}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              background: running ? '#1D4ED8' : '#2962FF',
              color: '#FFFFFF',
              border: 'none',
              borderRadius: 6,
              padding: '7px 14px',
              fontSize: 12,
              fontWeight: 700,
              cursor: running ? 'wait' : 'pointer',
              opacity: running ? 0.8 : 1,
            }}
          >
            {running ? <RefreshCw size={14} className="animate-spin" /> : <Play size={14} />}
            <span>
              {running && diagProgress
                ? `Analyzing ${diagProgress.completed}/${diagProgress.total}…`
                : running
                  ? 'Running Autopsy…'
                  : 'Run Agent Diagnostics'}
            </span>
          </button>

          <button
            type="button"
            data-testid="ai-lab-force-refresh-btn"
            title="Bypass 15m cache and recompute fresh 180d diagnostics"
            onClick={() => runDiagnostics(undefined, true)}
            disabled={running}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              background: surfaceBg,
              color: ink,
              border: `1px solid ${border}`,
              borderRadius: 6,
              padding: '7px 10px',
              fontSize: 11.5,
              fontWeight: 600,
              cursor: running ? 'not-allowed' : 'pointer',
              opacity: running ? 0.55 : 1,
            }}
          >
            <RefreshCw size={13} className={running ? 'animate-spin' : ''} />
            <span>Force Refresh</span>
          </button>
        </div>
      </div>

      {running && diagProgress && (
        <div
          data-testid="ai-lab-progress-bar"
          style={{
            background: panelBg,
            border: '1px solid rgba(41, 98, 255, 0.38)',
            borderRadius: 8,
            padding: '10px 14px',
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
            fontFamily: 'JetBrains Mono, monospace',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 11.5 }}>
            <span style={{ color: ink, fontWeight: 700 }}>
              {diagProgress.total > 0
                ? `Analyzing Agent ${diagProgress.completed}/${diagProgress.total}: ${diagProgress.currentAgentName || 'Processing…'}`
                : diagProgress.currentAgentName || 'Starting diagnostics…'}
            </span>
            <span style={{ color: '#60A5FA', fontWeight: 700 }}>{Math.round(diagProgress.percent)}%</span>
          </div>
          <div
            style={{
              width: '100%',
              height: 6,
              borderRadius: 99,
              background: dark ? '#1E2536' : '#E5E7EB',
              overflow: 'hidden',
            }}
          >
            <div
              style={{
                width: `${Math.max(4, Math.min(100, diagProgress.percent))}%`,
                height: '100%',
                borderRadius: 99,
                background: 'linear-gradient(90deg, #2962FF, #38BDF8)',
                transition: 'width 200ms ease',
              }}
            />
          </div>
        </div>
      )}

      {error && (
        <div
          role="alert"
          data-testid="ai-lab-error-banner"
          style={{
            background: 'rgba(239, 83, 80, 0.14)',
            border: '1px solid rgba(239, 83, 80, 0.45)',
            borderRadius: 8,
            padding: '10px 14px',
            color: '#EF5350',
            fontSize: 12,
            fontFamily: 'JetBrains Mono, monospace',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
            flexWrap: 'wrap',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 1, minWidth: 220 }}>
            <AlertTriangle size={15} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
          <button
            type="button"
            data-testid="ai-lab-retry-button"
            onClick={handleRetry}
            disabled={retrying}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '5px 11px',
              borderRadius: 6,
              border: '1px solid rgba(239, 83, 80, 0.5)',
              background: 'rgba(239, 83, 80, 0.16)',
              color: '#EF5350',
              fontSize: 11.5,
              fontWeight: 700,
              cursor: retrying ? 'wait' : 'pointer',
              fontFamily: 'JetBrains Mono, monospace',
            }}
          >
            <RefreshCw size={12} className={retrying ? 'animate-spin' : ''} />
            <span>{retrying ? 'Checking /api/health…' : 'Retry'}</span>
          </button>
        </div>
      )}

      {upgradeBanner && (
        <div
          style={{
            background: 'rgba(38, 166, 154, 0.14)',
            border: '1px solid rgba(38, 166, 154, 0.45)',
            borderRadius: 8,
            padding: '10px 14px',
            color: dark ? '#6EE7B7' : '#065F46',
            fontSize: 12,
            fontFamily: 'JetBrains Mono, monospace',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 10,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <CheckCircle2 size={16} />
            <span>{upgradeBanner.message}</span>
          </div>
          <button
            type="button"
            onClick={() => setUpgradeBanner(null)}
            style={{ background: 'transparent', border: 'none', color: muted, cursor: 'pointer', fontSize: 11 }}
          >
            Dismiss
          </button>
        </div>
      )}

      {/* 9-Agent Fleet Grid */}
      {runData && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(250px, 1fr))', gap: 10 }}>
          {runData.reports.map((rep) => {
            const active = focusedReport?.strategy_id === rep.strategy_id;
            const posPnl = rep.metrics.net_pnl_usd >= 0;
            return (
              <button
                key={rep.strategy_id}
                type="button"
                onClick={() => setFocusedStrategyId(rep.strategy_id)}
                style={{
                  textAlign: 'left',
                  background: active ? (dark ? '#1E2638' : '#EFF6FF') : panelBg,
                  border: `1.5px solid ${active ? '#2962FF' : border}`,
                  borderRadius: 9,
                  padding: '11px 13px',
                  cursor: 'pointer',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 800, color: ink }}>{rep.name}</span>
                  <span
                    style={{
                      fontSize: 10,
                      fontWeight: 800,
                      padding: '1px 6px',
                      borderRadius: 4,
                      background: 'rgba(41,98,255,0.16)',
                      color: '#60A5FA',
                      fontFamily: 'JetBrains Mono, monospace',
                    }}
                  >
                    v{rep.version}
                  </span>
                </div>
                <div style={{ fontSize: 10, color: muted }}>{rep.category} · {rep.metrics.total_trades} trades</div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontFamily: 'JetBrains Mono, monospace', fontSize: 11.5, marginTop: 2 }}>
                  <span>PF <strong style={{ color: rep.metrics.profit_factor >= 1.25 ? '#26A69A' : '#F59E0B' }}>{rep.metrics.profit_factor.toFixed(2)}</strong></span>
                  <span>WR <strong>{rep.metrics.win_rate_pct.toFixed(1)}%</strong></span>
                  <span style={{ color: posPnl ? '#26A69A' : '#EF5350', fontWeight: 700 }}>
                    {posPnl ? '+' : ''}${rep.metrics.net_pnl_usd.toFixed(0)}
                  </span>
                </div>
                <div style={{ fontSize: 9.5, color: muted, fontFamily: 'JetBrains Mono, monospace', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  Top SL: <span style={{ color: '#EF5350' }}>{humanSLCause(rep.top_sl_cause)}</span>
                </div>
              </button>
            );
          })}
        </div>
      )}

      {/* Detailed Focused Agent Diagnostic Report */}
      {focusedReport && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {/* Report Header + One-Click Upgrade CTA */}
          <div
            style={{
              background: panelBg,
              border: `1px solid ${border}`,
              borderRadius: 10,
              padding: 16,
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
            }}
          >
            <div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 15, fontWeight: 800, color: ink }}>
                <Award size={17} style={{ color: '#F59E0B' }} />
                <span>{focusedReport.name} — Agent Diagnostic Report</span>
                <span
                  style={{
                    fontSize: 10.5,
                    fontWeight: 700,
                    padding: '2px 8px',
                    borderRadius: 4,
                    background: 'rgba(41,98,255,0.16)',
                    color: '#60A5FA',
                    fontFamily: 'JetBrains Mono, monospace',
                  }}
                >
                  Active v{focusedReport.version} · {focusedReport.symbol} {focusedReport.resolution.toUpperCase()} ({focusedReport.bars_analyzed} bars)
                </span>
              </div>
              <div style={{ fontSize: 11.5, color: muted, marginTop: 4, fontFamily: 'JetBrains Mono, monospace' }}>
                Avg Realized R: <strong>{focusedReport.metrics.avg_realized_r}R</strong> · Max Runner Captured: <strong style={{ color: '#26A69A' }}>{focusedReport.metrics.max_realized_r}R</strong> · Sharpe: <strong>{focusedReport.metrics.sharpe_ratio}</strong> · Max DD: <strong style={{ color: '#EF5350' }}>{focusedReport.metrics.max_drawdown_pct}%</strong>
              </div>
            </div>

            <button
              type="button"
              onClick={() => handleApplyUpgrade(focusedReport)}
              disabled={upgradingId === focusedReport.strategy_id}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 7,
                background: '#059669',
                color: '#FFFFFF',
                border: 'none',
                borderRadius: 7,
                padding: '9px 16px',
                fontSize: 12,
                fontWeight: 800,
                cursor: upgradingId === focusedReport.strategy_id ? 'wait' : 'pointer',
                boxShadow: '0 4px 14px rgba(5,150,105,0.35)',
              }}
            >
              <Sparkles size={15} />
              <span>
                {upgradingId === focusedReport.strategy_id
                  ? 'Validating OOS & Applying…'
                  : `Apply Agent Upgrade to Strategy (v${focusedReport.version} → v${focusedReport.version + 1})`}
              </span>
            </button>
          </div>

          {/* Recommendations + OOS Before/After Proof */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 14 }}>
            <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14 }}>
              <div style={{ fontSize: 12.5, fontWeight: 800, color: ink, marginBottom: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
                <TrendingUp size={15} style={{ color: '#26A69A' }} />
                <span>Recommended Parameter Upgrades (Auto-Derived)</span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {focusedReport.recommendations.map((rec) => (
                  <div
                    key={rec.field}
                    style={{
                      background: surfaceBg,
                      border: `1px solid ${border}`,
                      borderRadius: 7,
                      padding: '8px 10px',
                      fontFamily: 'JetBrains Mono, monospace',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11.5 }}>
                      <span style={{ fontWeight: 700, color: ink }}>{rec.label}</span>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 11 }}>
                        <span style={{ color: '#EF5350' }}>{String(rec.current)}</span>
                        <ArrowRight size={12} style={{ color: muted }} />
                        <span style={{ color: '#26A69A', fontWeight: 800 }}>{String(rec.recommended)}</span>
                      </span>
                    </div>
                    <div style={{ fontSize: 10.5, color: muted, marginTop: 3 }}>{rec.rationale}</div>
                  </div>
                ))}
              </div>
            </div>

            {focusedReport.oos_comparison && (
              <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14 }}>
                <div style={{ fontSize: 12.5, fontWeight: 800, color: ink, marginBottom: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
                  <ShieldCheck size={15} style={{ color: '#3B82F6' }} />
                  <span>Out-of-Sample Walk-Forward Proof (Final 35% Holdout)</span>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, fontFamily: 'JetBrains Mono, monospace' }}>
                  <div style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 8, padding: 10 }}>
                    <div style={{ fontSize: 10, color: muted, fontWeight: 700 }}>BEFORE (v{focusedReport.version})</div>
                    <div style={{ fontSize: 13, fontWeight: 800, color: ink, marginTop: 4 }}>
                      PF {focusedReport.oos_comparison.before.pf.toFixed(2)} · Sharpe {focusedReport.oos_comparison.before.sharpe.toFixed(2)}
                    </div>
                    <div style={{ fontSize: 11, color: muted, marginTop: 3 }}>
                      WR {focusedReport.oos_comparison.before.win_rate_pct.toFixed(1)}% · {focusedReport.oos_comparison.before.trades} trades
                    </div>
                  </div>
                  <div style={{ background: surfaceBg, border: '1px solid rgba(38,166,154,0.45)', borderRadius: 8, padding: 10 }}>
                    <div style={{ fontSize: 10, color: '#26A69A', fontWeight: 700 }}>AFTER UPGRADE (v{focusedReport.version + 1})</div>
                    <div style={{ fontSize: 13, fontWeight: 800, color: '#26A69A', marginTop: 4 }}>
                      PF {focusedReport.oos_comparison.after.pf.toFixed(2)} · Sharpe {focusedReport.oos_comparison.after.sharpe.toFixed(2)}
                    </div>
                    <div style={{ fontSize: 11, color: muted, marginTop: 3 }}>
                      WR {focusedReport.oos_comparison.after.win_rate_pct.toFixed(1)}% · {focusedReport.oos_comparison.after.trades} trades
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* 5-Regime & Session Breakdown */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: 14 }}>
            <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14 }}>
              <div style={{ fontSize: 12.5, fontWeight: 800, color: ink, marginBottom: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
                <Activity size={15} style={{ color: '#2962FF' }} />
                <span>5-Regime Market Breakdown</span>
              </div>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5, fontFamily: 'JetBrains Mono, monospace' }}>
                <thead>
                  <tr style={{ color: muted, borderBottom: `1px solid ${border}`, textAlign: 'left' }}>
                    <th style={{ padding: '6px 4px' }}>Regime</th>
                    <th>Trades</th>
                    <th>Win Rate</th>
                    <th>Avg R</th>
                    <th>Net PnL</th>
                  </tr>
                </thead>
                <tbody>
                  {focusedReport.regime_breakdown.map((rg) => (
                    <tr key={rg.regime} style={{ borderBottom: `1px solid ${border}` }}>
                      <td style={{ padding: '7px 4px', fontWeight: 700, color: ink }}>{rg.regime}</td>
                      <td>{rg.trades}</td>
                      <td style={{ color: rg.win_rate_pct >= 50 ? '#26A69A' : '#F59E0B', fontWeight: 700 }}>
                        {rg.win_rate_pct.toFixed(1)}%
                      </td>
                      <td>{rg.avg_r.toFixed(2)}R</td>
                      <td style={{ color: rg.net_pnl_usd >= 0 ? '#26A69A' : '#EF5350', fontWeight: 700 }}>
                        {rg.net_pnl_usd >= 0 ? '+' : ''}${rg.net_pnl_usd.toFixed(2)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* SL Root Causes vs TP Edge Drivers */}
            <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14, display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <div style={{ fontSize: 12, fontWeight: 800, color: '#EF5350', marginBottom: 6 }}>
                  SL Root-Cause Failure Diagnosis (6 Causes)
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>
                  {Object.entries(focusedReport.sl_causes).map(([k, count]) => {
                    const maxSl = Math.max(1, ...Object.values(focusedReport.sl_causes));
                    return (
                      <div key={k} style={{ display: 'grid', gridTemplateColumns: '190px 1fr 32px', alignItems: 'center', gap: 8 }}>
                        <span style={{ color: ink, fontSize: 10.5 }}>{humanSLCause(k)}</span>
                        <div style={{ height: 7, background: surfaceBg, borderRadius: 99, overflow: 'hidden' }}>
                          <div style={{ width: `${(count / maxSl) * 100}%`, height: '100%', background: '#EF5350' }} />
                        </div>
                        <span style={{ textAlign: 'right', color: muted, fontWeight: 700 }}>{count}</span>
                      </div>
                    );
                  })}
                </div>
              </div>

              <div>
                <div style={{ fontSize: 12, fontWeight: 800, color: '#26A69A', marginBottom: 6 }}>
                  Winning Trade (TP) Edge Drivers
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, fontFamily: 'JetBrains Mono, monospace', fontSize: 11 }}>
                  {Object.entries(focusedReport.tp_drivers).map(([k, count]) => {
                    const maxTp = Math.max(1, ...Object.values(focusedReport.tp_drivers));
                    return (
                      <div key={k} style={{ display: 'grid', gridTemplateColumns: '190px 1fr 32px', alignItems: 'center', gap: 8 }}>
                        <span style={{ color: ink, fontSize: 10.5 }}>{k}</span>
                        <div style={{ height: 7, background: surfaceBg, borderRadius: 99, overflow: 'hidden' }}>
                          <div style={{ width: `${(count / maxTp) * 100}%`, height: '100%', background: '#26A69A' }} />
                        </div>
                        <span style={{ textAlign: 'right', color: muted, fontWeight: 700 }}>{count}</span>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          </div>

          {/* Harness² Modular Strategy Editor & Overnight Multi-Asset Tournament */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))', gap: 14 }}>
            <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <div>
                  <div style={{ fontSize: 12.5, fontWeight: 800, color: ink }}>
                    Harness² Modular Config &amp; Compose Gate (60d OOS)
                  </div>
                  <div style={{ fontSize: 10.5, color: muted }}>
                    Propose → Probe → Compose (only if ΔOOS PF ≥ +0.10 and MC p95 DD ≤ 25%)
                  </div>
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, fontFamily: 'JetBrains Mono, monospace' }}>
                  <button
                    type="button"
                    onClick={() => handleRunHarness2('sequential')}
                    disabled={harnessBusy}
                    style={{
                      padding: '5px 9px',
                      borderRadius: 6,
                      border: `1px solid ${harnessMode === 'sequential' ? '#2962FF' : border}`,
                      background: surfaceBg,
                      color: ink,
                      fontSize: 10.5,
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    Run Sequential
                  </button>
                  <button
                    type="button"
                    onClick={() => handleRunHarness2('parallel')}
                    disabled={harnessBusy}
                    style={{
                      padding: '5px 10px',
                      borderRadius: 6,
                      border: 'none',
                      background: '#2962FF',
                      color: '#FFFFFF',
                      fontSize: 10.5,
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    {harnessBusy ? 'Probing...' : 'Run Parallel (K=3)'}
                  </button>
                  <button
                    type="button"
                    onClick={handleSaveHarnessConfig}
                    disabled={harnessBusy}
                    style={{
                      padding: '5px 9px',
                      borderRadius: 6,
                      border: 'none',
                      background: '#059669',
                      color: '#FFFFFF',
                      fontSize: 10.5,
                      fontWeight: 700,
                      cursor: 'pointer',
                    }}
                  >
                    Save Config
                  </button>
                </div>
              </div>

              {configMsg && (
                <div style={{ fontSize: 11, color: '#059669', fontWeight: 700, fontFamily: 'JetBrains Mono, monospace' }}>
                  {configMsg}
                </div>
              )}

              {/* 3 Editable Parameter Blocks: rules_config, filter_guardrails, sl_tp_policy */}
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(170px, 1fr))', gap: 8 }}>
                {[
                  { title: 'rules_config', state: rulesDraft, setter: setRulesDraft },
                  { title: 'filter_guardrails', state: filtersDraft, setter: setFiltersDraft },
                  { title: 'sl_tp_policy', state: slTpDraft, setter: setSlTpDraft },
                ].map((blk) => (
                  <div key={blk.title} style={{ background: surfaceBg, border: `1px solid ${border}`, borderRadius: 7, padding: 8 }}>
                    <div style={{ fontSize: 10, fontWeight: 800, color: '#3B82F6', fontFamily: 'JetBrains Mono, monospace', marginBottom: 6 }}>
                      {blk.title}
                    </div>
                    {Object.keys(blk.state).length === 0 ? (
                      <div style={{ fontSize: 10, color: muted }}>No keys</div>
                    ) : (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                        {Object.entries(blk.state).map(([k, v]) => (
                          <label key={k} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, fontSize: 10 }}>
                            <span style={{ color: muted, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={k}>
                              {k}
                            </span>
                            {k === 'entry_mode' ? (
                              <select
                                value={String(v || 'aggressive')}
                                onChange={(e) => blk.setter((prev) => ({ ...prev, [k]: e.target.value }))}
                                style={{ maxWidth: 120, padding: '2px 4px', borderRadius: 4, border: `1px solid ${border}`, background: panelBg, color: ink, fontFamily: 'JetBrains Mono, monospace', fontSize: 10 }}
                              >
                                <option value="aggressive">Aggressive: Liq Close</option>
                                <option value="conservative">Conservative: LTF Shift+Retest</option>
                              </select>
                            ) : typeof v === 'boolean' ? (
                              <input
                                type="checkbox"
                                checked={v}
                                onChange={(e) => blk.setter((prev) => ({ ...prev, [k]: e.target.checked }))}
                              />
                            ) : typeof v === 'number' ? (
                              <input
                                type="number"
                                step="any"
                                value={v}
                                onChange={(e) => blk.setter((prev) => ({ ...prev, [k]: Number(e.target.value) }))}
                                style={{ width: 64, padding: '2px 5px', borderRadius: 4, border: `1px solid ${border}`, background: panelBg, color: ink, fontFamily: 'JetBrains Mono, monospace', fontSize: 10 }}
                              />
                            ) : (
                              <input
                                type="text"
                                value={String(v)}
                                onChange={(e) => blk.setter((prev) => ({ ...prev, [k]: e.target.value }))}
                                style={{ width: 72, padding: '2px 5px', borderRadius: 4, border: `1px solid ${border}`, background: panelBg, color: ink, fontFamily: 'JetBrains Mono, monospace', fontSize: 10 }}
                              />
                            )}
                          </label>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>

              {harnessResult && (
                <div style={{ padding: 9, borderRadius: 6, background: surfaceBg, border: `1px solid ${harnessResult.composed ? 'rgba(5,150,105,0.45)' : 'rgba(217,119,6,0.45)'}`, fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                    <span style={{ fontWeight: 800, color: harnessResult.composed ? '#059669' : '#D97706' }}>
                      {harnessResult.composed ? `COMPOSED → v${harnessResult.version}` : 'COMPOSE GATE REJECTED'}
                    </span>
                    <span style={{ fontSize: 10, color: muted }}>
                      {harnessResult.mode.toUpperCase()} · K={harnessResult.k_branches} · Base PF {harnessResult.baseline_oos.oos_pf.toFixed(2)} → {harnessResult.winner.oos_pf.toFixed(2)} (Δ {harnessResult.winner.delta_pf >= 0 ? '+' : ''}{harnessResult.winner.delta_pf.toFixed(2)}) · MC p95 DD {harnessResult.winner.mc_p95_max_dd_pct.toFixed(1)}%
                    </span>
                  </div>
                  {harnessResult.rejection_reason && (
                    <div style={{ fontSize: 10, color: '#D97706' }}>{harnessResult.rejection_reason}</div>
                  )}
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 6 }}>
                    {harnessResult.candidates.map((c) => (
                      <span
                        key={c.label}
                        style={{
                          fontSize: 10,
                          padding: '3px 7px',
                          borderRadius: 4,
                          border: `1px solid ${c.passes_compose_gate ? 'rgba(5,150,105,0.45)' : border}`,
                          background: panelBg,
                          color: c.passes_compose_gate ? '#059669' : muted,
                        }}
                      >
                        {c.label}: PF {c.oos_pf.toFixed(2)} ({c.delta_pf >= 0 ? '+' : ''}{c.delta_pf.toFixed(2)}) · DD {c.mc_p95_max_dd_pct.toFixed(1)}%
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            {/* 5-Asset Overnight Tournament Leaderboard */}
            <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14, display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <div>
                  <div style={{ fontSize: 12.5, fontWeight: 800, color: ink }}>
                    Overnight 5-Asset Tournament (Top 3 Auto-Promoted)
                  </div>
                  <div style={{ fontSize: 10.5, color: muted }}>
                    ETHUSD · BTCUSD · XAUUSD · SOLUSD · ZECUSD ranked by OOS PF, Sharpe &amp; MC p95 DD
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleRunTournament}
                  disabled={tournamentBusy}
                  style={{
                    padding: '6px 11px',
                    borderRadius: 6,
                    border: 'none',
                    background: '#7C3AED',
                    color: '#FFFFFF',
                    fontSize: 11,
                    fontWeight: 700,
                    cursor: 'pointer',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {tournamentBusy ? 'Running Tournament...' : 'Run Tournament'}
                </button>
              </div>

              {tournamentData?.promoted_top3 && tournamentData.promoted_top3.length > 0 && (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 7 }}>
                  {tournamentData.promoted_top3.map((row, idx) => (
                    <div
                      key={`${row.display_symbol}-${row.strategy_id}`}
                      style={{
                        padding: 8,
                        borderRadius: 6,
                        background: 'rgba(16,185,129,0.1)',
                        border: '1px solid rgba(16,185,129,0.4)',
                        fontFamily: 'JetBrains Mono, monospace',
                      }}
                    >
                      <div style={{ fontSize: 10, fontWeight: 800, color: '#059669' }}>
                        #{idx + 1} PROMOTED · {row.display_symbol}
                      </div>
                      <div style={{ fontSize: 11, fontWeight: 700, color: ink, marginTop: 2 }}>{row.name}</div>
                      <div style={{ fontSize: 10, color: muted, marginTop: 2 }}>
                        PF {row.oos_pf.toFixed(2)} · Sh {row.oos_sharpe.toFixed(2)} · DD {row.mc_p95_max_dd_pct.toFixed(1)}%
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div style={{ overflowX: 'auto', maxHeight: 220 }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 10.5, fontFamily: 'JetBrains Mono, monospace' }}>
                  <thead>
                    <tr style={{ color: muted, borderBottom: `1px solid ${border}`, textAlign: 'left' }}>
                      <th style={{ padding: '5px 4px' }}>Asset</th>
                      <th>Strategy</th>
                      <th>Best Regime</th>
                      <th>OOS PF</th>
                      <th>Sharpe</th>
                      <th>MC DD</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {!tournamentData || tournamentData.leaderboard.length === 0 ? (
                      <tr>
                        <td colSpan={7} style={{ padding: 12, textAlign: 'center', color: muted }}>
                          Click &quot;Run Tournament&quot; to evaluate all {catalog.length || FALLBACK_AGENT_OPTIONS.length} agents across 5 assets on 60d Parquet data.
                        </td>
                      </tr>
                    ) : (
                      tournamentData.leaderboard.slice(0, 12).map((row) => (
                        <tr key={`${row.display_symbol}-${row.strategy_id}`} style={{ borderBottom: `1px solid ${border}` }}>
                          <td style={{ padding: '5px 4px', fontWeight: 700 }}>{row.display_symbol}</td>
                          <td>{row.strategy_id}</td>
                          <td style={{ color: muted }}>{row.best_regime}</td>
                          <td style={{ color: row.oos_pf >= 1.35 ? '#059669' : ink, fontWeight: 700 }}>{row.oos_pf.toFixed(2)}</td>
                          <td>{row.oos_sharpe.toFixed(2)}</td>
                          <td>{row.mc_p95_max_dd_pct.toFixed(1)}%</td>
                          <td style={{ color: row.promoted ? '#059669' : muted, fontWeight: row.promoted ? 800 : 500 }}>
                            {row.promoted ? 'PROMOTED' : `Score ${row.tournament_score.toFixed(1)}`}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          {/* neurotrader Monte Carlo Permutation Test (MCPT) & Parameter Stability Plateau */}
          <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14, display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 10 }}>
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 800, color: ink }}>
                  <ShieldCheck size={15} style={{ color: '#38BDF8' }} />
                  <span>neurotrader Monte Carlo Permutation Test (MCPT) &amp; Stability Plateau</span>
                  {mcptData?.overall_badge && (
                    <span
                      style={{
                        fontSize: 10,
                        fontWeight: 800,
                        padding: '2px 8px',
                        borderRadius: 4,
                        fontFamily: 'JetBrains Mono, monospace',
                        background:
                          mcptData.overall_badge.status === 'PASS'
                            ? 'rgba(16,185,129,0.16)'
                            : mcptData.overall_badge.status === 'OVERFIT_WARNING'
                              ? 'rgba(239,83,80,0.16)'
                              : 'rgba(245,158,11,0.16)',
                        color:
                          mcptData.overall_badge.status === 'PASS'
                            ? '#10B981'
                            : mcptData.overall_badge.status === 'OVERFIT_WARNING'
                              ? '#EF5350'
                              : '#F59E0B',
                      }}
                    >
                      {mcptData.overall_badge.label}
                    </span>
                  )}
                </div>
                <div style={{ fontSize: 10.5, color: muted, marginTop: 2 }}>
                  Vectorized [-1, 0, +1] pos[t]*log_ret[t+1] scoring · Relative log OHLC/gap permutation (In-Sample 200 · Walk-Forward start_index=train_window 100)
                </div>
              </div>
              <button
                type="button"
                onClick={() => runMcptCheck()}
                disabled={mcptLoading}
                style={{
                  padding: '6px 12px',
                  borderRadius: 6,
                  border: 'none',
                  background: '#0284C7',
                  color: '#FFFFFF',
                  fontSize: 11,
                  fontWeight: 700,
                  cursor: mcptLoading ? 'wait' : 'pointer',
                  fontFamily: 'JetBrains Mono, monospace',
                }}
              >
                {mcptLoading ? 'Running MCPT (300 Perms)...' : 'Run MCPT (200 IS / 100 WF)'}
              </button>
            </div>

            {mcptError && (
              <div
                role="alert"
                data-testid="ai-lab-mcpt-error-banner"
                style={{
                  background: 'rgba(239, 83, 80, 0.12)',
                  border: '1px solid rgba(239, 83, 80, 0.38)',
                  borderRadius: 6,
                  padding: '8px 10px',
                  fontSize: 11,
                  color: '#EF5350',
                  fontFamily: 'JetBrains Mono, monospace',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  flexWrap: 'wrap',
                }}
              >
                <span>{mcptError}</span>
                <button
                  type="button"
                  data-testid="ai-lab-mcpt-retry-button"
                  onClick={handleRetryMcpt}
                  disabled={mcptRetrying}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 5,
                    padding: '4px 9px',
                    borderRadius: 5,
                    border: '1px solid rgba(239, 83, 80, 0.48)',
                    background: 'rgba(239, 83, 80, 0.16)',
                    color: '#EF5350',
                    fontSize: 10.5,
                    fontWeight: 700,
                    cursor: mcptRetrying ? 'wait' : 'pointer',
                    fontFamily: 'JetBrains Mono, monospace',
                  }}
                >
                  <RefreshCw size={11} className={mcptRetrying ? 'animate-spin' : ''} />
                  <span>{mcptRetrying ? 'Checking /api/health…' : 'Retry'}</span>
                </button>
              </div>
            )}

            {mcptData && (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
                {[
                  { title: `In-Sample MCPT (${mcptData.in_sample.n_permutations} Perms)`, block: mcptData.in_sample },
                  { title: `Walk-Forward MCPT (${mcptData.walk_forward.n_permutations} Perms · start_index=${mcptData.walk_forward.train_window})`, block: mcptData.walk_forward },
                ].map(({ title, block }: { title: string; block: MCPTDistributionBlock }) => {
                  const maxCnt = Math.max(1, ...block.histogram.bins.map((b) => b.count));
                  const badgeColor =
                    block.badge.status === 'PASS'
                      ? '#10B981'
                      : block.badge.status === 'OVERFIT_WARNING'
                        ? '#EF5350'
                        : '#F59E0B';
                  return (
                    <div
                      key={title}
                      style={{
                        background: surfaceBg,
                        border: `1px solid ${border}`,
                        borderRadius: 8,
                        padding: 10,
                        display: 'flex',
                        flexDirection: 'column',
                        gap: 8,
                      }}
                    >
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                        <span style={{ fontSize: 11, fontWeight: 800, color: ink }}>{title}</span>
                        <span
                          style={{
                            fontSize: 9.5,
                            fontWeight: 800,
                            padding: '2px 6px',
                            borderRadius: 4,
                            fontFamily: 'JetBrains Mono, monospace',
                            background: `${badgeColor}22`,
                            color: badgeColor,
                          }}
                        >
                          {block.badge.status === 'OVERFIT_WARNING' ? 'OVERFIT WARNING' : block.badge.status} · p={block.p_value.toFixed(4)}
                        </span>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, fontFamily: 'JetBrains Mono, monospace', color: muted }}>
                        <span>Real PF: <strong style={{ color: '#38BDF8' }}>{block.real_pf.toFixed(2)}</strong></span>
                        <span>Perm Mean: <strong>{block.histogram.perm_mean_pf.toFixed(2)}</strong></span>
                        <span>P95: <strong>{block.histogram.perm_p95_pf.toFixed(2)}</strong></span>
                        <span>Sharpe: <strong>{block.real_sharpe.toFixed(2)}</strong></span>
                      </div>

                      {/* Real vs Permuted PF Histogram */}
                      <div style={{ display: 'flex', alignItems: 'flex-end', gap: 2, height: 68, paddingTop: 6, borderBottom: `1px solid ${border}` }}>
                        {block.histogram.bins.map((bin, bIdx) => {
                          const hPct = Math.max(4, Math.round((bin.count / maxCnt) * 100));
                          return (
                            <div
                              key={`${bin.label}-${bIdx}`}
                              title={`PF ${bin.label}: ${bin.count} perms${bin.is_real_bucket ? ' [REAL STRATEGY]' : ''}`}
                              style={{
                                flex: 1,
                                height: `${hPct}%`,
                                borderRadius: '2px 2px 0 0',
                                background: bin.is_real_bucket ? badgeColor : 'rgba(100,116,139,0.45)',
                                border: bin.is_real_bucket ? `1px solid ${badgeColor}` : 'none',
                              }}
                            />
                          );
                        })}
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 9, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
                        <span>Min {block.histogram.bins[0]?.bin_start.toFixed(2)}</span>
                        <span>Colored Bar = Real PF ({block.real_pf.toFixed(2)})</span>
                        <span>Max {block.histogram.bins[block.histogram.bins.length - 1]?.bin_end.toFixed(2)}</span>
                      </div>
                    </div>
                  );
                })}

                {/* Parameter Stability Plateau Check */}
                <div
                  style={{
                    background: surfaceBg,
                    border: `1px solid ${border}`,
                    borderRadius: 8,
                    padding: 10,
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontSize: 11, fontWeight: 800, color: ink }}>Parameter Stability Plateau</span>
                    <span
                      style={{
                        fontSize: 9.5,
                        fontWeight: 800,
                        padding: '2px 6px',
                        borderRadius: 4,
                        fontFamily: 'JetBrains Mono, monospace',
                        background:
                          mcptData.stability_plateau.verdict === 'PLATEAU_STABLE'
                            ? 'rgba(16,185,129,0.16)'
                            : mcptData.stability_plateau.verdict === 'MODERATE_PLATEAU'
                              ? 'rgba(245,158,11,0.16)'
                              : 'rgba(239,83,80,0.16)',
                        color:
                          mcptData.stability_plateau.verdict === 'PLATEAU_STABLE'
                            ? '#10B981'
                            : mcptData.stability_plateau.verdict === 'MODERATE_PLATEAU'
                              ? '#F59E0B'
                              : '#EF5350',
                      }}
                    >
                      {mcptData.stability_plateau.verdict} ({mcptData.stability_plateau.stability_score.toFixed(0)}/100)
                    </span>
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, fontFamily: 'JetBrains Mono, monospace', color: muted }}>
                    <span>Profitable Cells: <strong>{mcptData.stability_plateau.profitable_pct.toFixed(0)}%</strong></span>
                    <span>Center PF: <strong>{mcptData.stability_plateau.center_pf.toFixed(2)}</strong></span>
                    <span>Mean PF: <strong>{mcptData.stability_plateau.neighbor_mean_pf.toFixed(2)}</strong></span>
                  </div>

                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: `repeat(${Math.max(1, mcptData.stability_plateau.atr_values?.length || 5)}, minmax(0, 1fr))`,
                      gap: 3,
                    }}
                  >
                    {mcptData.stability_plateau.grid.map((cell, cIdx) => {
                      const pf = cell.profit_factor;
                      const bgCell =
                        pf >= 1.25
                          ? 'rgba(16,185,129,0.28)'
                          : pf > 1.0
                            ? 'rgba(56,189,248,0.20)'
                            : 'rgba(239,83,80,0.20)';
                      return (
                        <div
                          key={`${cell.atr_sl_mult}-${cell.cooldown_bars}-${cIdx}`}
                          title={`ATR x${cell.atr_sl_mult} · Cooldown ${cell.cooldown_bars}b → PF ${pf.toFixed(2)} (${cell.signal_bars} sigs)`}
                          style={{
                            padding: '4px 2px',
                            textAlign: 'center',
                            borderRadius: 4,
                            background: bgCell,
                            border: cell.is_center ? '1.5px solid #F59E0B' : `1px solid ${border}`,
                            fontSize: 9.5,
                            fontWeight: cell.is_center ? 800 : 600,
                            fontFamily: 'JetBrains Mono, monospace',
                            color: ink,
                          }}
                        >
                          {pf.toFixed(2)}
                        </div>
                      );
                    })}
                  </div>
                  <div style={{ fontSize: 9, color: muted, fontFamily: 'JetBrains Mono, monospace' }}>
                    Cols: atr_sl_mult · Rows: cooldown_bars · Gold border = active center param
                  </div>
                </div>
              </div>
            )}
          </div>

          {/* Per-Trade Autopsy Ledger */}
          <div style={{ background: panelBg, border: `1px solid ${border}`, borderRadius: 10, padding: 14 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
              <div style={{ fontSize: 12.5, fontWeight: 800, color: ink }}>
                Automated TP/SL Trade Autopsy Log ({filteredTrades.length})
              </div>
              <div style={{ display: 'flex', gap: 4, fontFamily: 'JetBrains Mono, monospace' }}>
                {(['ALL', 'WIN', 'LOSS'] as const).map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setTradeFilter(f)}
                    style={{
                      padding: '4px 9px',
                      fontSize: 10.5,
                      fontWeight: 700,
                      borderRadius: 5,
                      border: `1px solid ${tradeFilter === f ? '#2962FF' : border}`,
                      background: tradeFilter === f ? '#2962FF' : surfaceBg,
                      color: tradeFilter === f ? '#FFFFFF' : muted,
                      cursor: 'pointer',
                    }}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>

            <div style={{ overflowX: 'auto', maxHeight: 340, overflowY: 'auto' }}>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11, fontFamily: 'JetBrains Mono, monospace' }}>
                <thead>
                  <tr style={{ color: muted, borderBottom: `1px solid ${border}`, textAlign: 'left' }}>
                    <th style={{ padding: '6px 6px' }}>Entry (IST)</th>
                    <th>Side</th>
                    <th>Regime</th>
                    <th>Outcome</th>
                    <th>Realized</th>
                    <th>MFE</th>
                    <th>Autopsy Tag</th>
                    <th>Forensic Note</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredTrades.map((tr) => (
                    <tr key={tr.trade_id} style={{ borderBottom: `1px solid ${border}` }}>
                      <td style={{ padding: '6px 6px', whiteSpace: 'nowrap' }}>{fmtIST(tr.entry_time)}</td>
                      <td style={{ color: tr.side === 'LONG' ? '#26A69A' : '#EF5350', fontWeight: 700 }}>{tr.side}</td>
                      <td>{tr.regime}</td>
                      <td style={{ color: tr.outcome === 'WIN' ? '#26A69A' : '#EF5350', fontWeight: 800 }}>
                        {tr.outcome} ({tr.exit_reason})
                      </td>
                      <td style={{ color: tr.realized_r >= 0 ? '#26A69A' : '#EF5350', fontWeight: 700 }}>
                        {tr.realized_r >= 0 ? '+' : ''}{tr.realized_r}R
                      </td>
                      <td>{tr.mfe_r}R</td>
                      <td>
                        <span
                          style={{
                            padding: '2px 6px',
                            borderRadius: 4,
                            fontSize: 10,
                            fontWeight: 700,
                            background: tr.outcome === 'WIN' ? 'rgba(38,166,154,0.16)' : 'rgba(239,83,80,0.16)',
                            color: tr.outcome === 'WIN' ? '#26A69A' : '#EF5350',
                          }}
                        >
                          {tr.outcome === 'WIN' ? tr.primary_tag : humanSLCause(tr.primary_tag)}
                        </span>
                      </td>
                      <td style={{ color: muted, maxWidth: 320 }}>{tr.detail}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
